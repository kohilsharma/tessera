#!/usr/bin/env node
// Read queue/run state before the scheduler switch. Mutations require an isolated Redis and database,
// except in the founder-run switch (S01-27), which opts in to the reference with TESSERA_ALLOW_REFERENCE=1.
const { Queue } = require("../backend/node_modules/bullmq");
const { Client } = require("../backend/node_modules/pg");
const { parse } = require("../backend/node_modules/dotenv");
const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");

const queues = ["ingestion", "clustering", "graph"];
const tables = { ingestion: "ingestion_runs", clustering: "clustering_runs", graph: "entity_resolution_runs" };
const [command, queueName, jobId] = process.argv.slice(2);

async function main() {
  if (!["inspect", "remove-schedules", "discard"].includes(command)) {
    throw new Error("Usage: DATABASE_URL=<clone> REDIS_URL=<isolated> (or the reference pair with TESSERA_ALLOW_REFERENCE=1) node scripts/bullmq-jobs.cjs inspect|remove-schedules|discard <queue> <job-id>");
  }
  const allowReference = process.env.TESSERA_ALLOW_REFERENCE === "1";
  const database = new URL(process.env.DATABASE_URL);
  const redis = new URL(process.env.REDIS_URL);
  // "/tessera" and the env name mirror REFERENCE_DATABASE and ALLOW_REFERENCE_ENV in server/src/tessera/db/guards.py.
  const referenceDatabase = database.pathname === "/tessera";
  const allowedDatabase = /^\/tessera_[a-z0-9_]+$/.test(database.pathname) || (allowReference && referenceDatabase);
  if (!allowedDatabase || database.search) {
    throw new Error("DATABASE_URL must name an isolated tessera_* clone without routing parameters (the reference needs TESSERA_ALLOW_REFERENCE=1)");
  }
  const reference = parse(readFileSync(resolve(__dirname, "../backend/.env")));
  const referenceRedis = new URL(reference.REDIS_URL);
  const endpoint = (url) => `${["localhost", "127.0.0.1", "::1", "[::1]"].includes(url.hostname) ? "local" : url.hostname}:${url.port || "6379"}${url.pathname.replace(/^\/?$/, "/0")}`;
  const isReferenceRedis = endpoint(redis) === endpoint(referenceRedis);
  if (isReferenceRedis && !allowReference) throw new Error("Refusing the reference Redis; use a separate clone Redis");
  // A mixed pair would reconcile one installation's jobs against another's run rows.
  if (isReferenceRedis !== referenceDatabase) throw new Error("Pair the reference database with the reference Redis, or a clone with a separate Redis");
  const client = new Client({ connectionString: database.href });
  await client.connect();
  try {
    for (const name of queues) {
      const queue = new Queue(name, { connection: { url: redis.href } });
      try {
        const schedules = await queue.getJobSchedulers(0, -1, true);
        if (command === "remove-schedules") {
          for (const schedule of schedules) await queue.removeJobScheduler(schedule.key);
          console.log(JSON.stringify({ queue: name, removedSchedules: schedules.map((s) => s.key) }));
          continue;
        }
        if (command === "discard") {
          if (name !== queueName) continue;
          const job = await queue.getJob(jobId);
          if (!job) throw new Error(`No ${name} job ${jobId}`);
          await job.remove(); // BullMQ refuses a locked active job; never force-release its lock.
          console.log(JSON.stringify({ queue: name, discarded: jobId }));
          continue;
        }
        const jobs = await queue.getJobs(["waiting", "active", "delayed", "prioritized", "waiting-children", "failed"], 0, -1, true);
        const inspected = [];
        for (const job of jobs) {
          const result = await client.query(
            `SELECT * FROM ${tables[name]} WHERE "startedAt" >= $1 OR status = 'running' ORDER BY "startedAt"`,
            [new Date(job.timestamp)],
          );
          inspected.push({ id: job.id, name: job.name, data: job.data, state: await job.getState(), timestamp: job.timestamp,
            candidates: result.rows.filter((row) => name !== "ingestion" || row.connectorId === job.data.connectorId),
            reconciliation: job.name === "tick" ? "tick has no domain run row; inspect its fan-out and retention" : "candidate rows require operator review; BullMQ job ids are not run ids" });
        }
        console.log(JSON.stringify({ queue: name, schedules, counts: await queue.getJobCounts(), jobs: inspected }));
      } finally {
        await queue.close();
      }
    }
  } finally {
    await client.end();
  }
}
main().catch((error) => { console.error(error.message); process.exitCode = 1; });

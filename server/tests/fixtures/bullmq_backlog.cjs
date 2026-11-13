// Isolated S01-23 drain rehearsal: no reference worker or domain code is started.
const { Queue, Worker } = require("../../../backend/node_modules/bullmq");
async function main() {
  for (const name of ["ingestion", "clustering", "graph"]) {
    const connection = { url: process.env.REDIS_URL };
    const queue = new Queue(name, { connection });
    await queue.upsertJobScheduler("tick", { pattern: name === "ingestion" ? "0 */15 * * * *" : `0 ${name === "clustering" ? 5 : 20} * * * *` }, { name: "tick" });
    await queue.add("run", {}, { jobId: "waiting-run" });
    await queue.add("run", {}, { jobId: "delayed-run", delay: 86400000 });
    const worker = new Worker(name, async () => {}, { connection, autorun: false });
    const active = await worker.getNextJob("rehearsal-lock");
    if (!active) throw new Error("No active backlog job");
    await queue.add("run", {}, { jobId: "second-waiting-run" });
    await worker.close();
    await queue.close();
  }
}
main().catch((error) => { console.error(error); process.exitCode = 1; });

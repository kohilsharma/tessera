// Called by parity/test_flashcards_empty.py against clone A. The frozen reference stays untouched.
import "../../../backend/node_modules/reflect-metadata";
import assert from "node:assert/strict";
import request from "../../../backend/node_modules/supertest";
import { createApp } from "../../../backend/src/app";
import { AppDataSource } from "../../../backend/src/data-source";
import { MockSynthesisProvider } from "../../../backend/src/synthesis/MockSynthesisProvider";

let calls = 0;
MockSynthesisProvider.prototype.complete = async () => { calls += 1; return "{}"; };

async function main() {
  await AppDataSource.initialize();
  try {
    const res = await request(createApp()).post("/api/v1/flashcards/search")
      .set("Authorization", process.env.PARITY_AUTH!)
      .set("X-Request-Id", "parity-flashcards-search-empty-provider")
      .send({ q: "said", count: 5, answerLength: "full" });
    assert.equal(calls, 1, "the empty provider must be called, not bypassed by the cache");
    console.log("PARITY_RESPONSE " + JSON.stringify({ status: res.status, headers: res.headers, body: res.text }));
  } finally {
    await AppDataSource.destroy();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });

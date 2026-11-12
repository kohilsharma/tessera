// Called by parity/test_gdelt_retention.py against clone A: the reference's own prune, once. The frozen reference stays untouched.
import "../../../backend/node_modules/reflect-metadata";
import { AppDataSource } from "../../../backend/src/data-source";
import { pruneExpiredGdeltArticles } from "../../../backend/src/ingestion/retention";

async function main() {
  await AppDataSource.initialize();
  try {
    console.log("PARITY_PRUNED " + (await pruneExpiredGdeltArticles()));
  } finally {
    await AppDataSource.destroy();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });

// Called by parity/test_clustering_pass.py against clone A: the reference's own clustering pass, merge and unmerge, once each.
// The frozen reference stays untouched. Mock providers only (EMBEDDING_PROVIDER, SYNTHESIS_PROVIDER are pinned by the caller).
//   tsx clustering_pass.ts pass                      -> PARITY_RUN <json of the ClusteringRun row> and PARITY_MS <elapsed>
//   tsx clustering_pass.ts merge <survivor> <merged> -> PARITY_MERGE <json>
//   tsx clustering_pass.ts unmerge <mergeId>         -> PARITY_UNMERGE <json>
import "../../../backend/node_modules/reflect-metadata";
import { AppDataSource } from "../../../backend/src/data-source";
import { createEmbeddingProvider } from "../../../backend/src/embeddings";
import { createSynthesisProvider } from "../../../backend/src/synthesis";
import { mergeStories, unmergeStory } from "../../../backend/src/clustering/merge";
import { runClustering } from "../../../backend/src/clustering/runClustering";

async function main() {
  const [mode, ...args] = process.argv.slice(2);
  await AppDataSource.initialize();
  try {
    if (mode === "pass") {
      const started = Date.now();
      const run = await runClustering({ embedder: createEmbeddingProvider(), namer: createSynthesisProvider() });
      console.log("PARITY_MS " + (Date.now() - started));
      console.log("PARITY_RUN " + JSON.stringify(run));
    } else if (mode === "merge") {
      console.log("PARITY_MERGE " + JSON.stringify(await mergeStories(args[0], args[1])));
    } else if (mode === "unmerge") {
      console.log("PARITY_UNMERGE " + JSON.stringify(await unmergeStory(args[0])));
    } else {
      throw new Error(`unknown mode ${mode}`);
    }
  } finally {
    await AppDataSource.destroy();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });

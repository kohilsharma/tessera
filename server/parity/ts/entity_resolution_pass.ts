// Called by parity/test_entity_resolution_pass.py against clone A: the reference's own resolution pass and merge decision.
// The frozen reference stays untouched. No provider is involved: resolution reads annotations that are already staged.
//   tsx entity_resolution_pass.ts pass                          -> PARITY_MS <elapsed> and PARITY_RUN <json of the EntityResolutionRun row>
//   tsx entity_resolution_pass.ts decide <proposalId> <decision> <userId> -> PARITY_DECISION <json>
import "../../../backend/node_modules/reflect-metadata";
import { AppDataSource } from "../../../backend/src/data-source";
import { decideMergeProposal, type MergeProposalDecision } from "../../../backend/src/graph/merge";
import { runEntityResolution } from "../../../backend/src/graph/runEntityResolution";

async function main() {
  const [mode, ...args] = process.argv.slice(2);
  await AppDataSource.initialize();
  try {
    if (mode === "pass") {
      const started = Date.now();
      const run = await runEntityResolution();
      console.log("PARITY_MS " + (Date.now() - started));
      console.log("PARITY_RUN " + JSON.stringify(run));
    } else if (mode === "decide") {
      console.log("PARITY_DECISION " + JSON.stringify(await decideMergeProposal(args[0], args[1] as MergeProposalDecision, args[2])));
    } else {
      throw new Error(`unknown mode ${mode}`);
    }
  } finally {
    await AppDataSource.destroy();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });

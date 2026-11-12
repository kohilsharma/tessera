// Writes server/tests/fixtures/ts_sm2.json: inputs and the values the reference TS code returns for them.
// Run:
//   cd backend && NODE_ENV=test npx tsx ../server/tests/ts/sm2_fixtures.ts
// Nothing here is computed by the Python port; test_flashcards.py only reads the file.
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { dueAfter, reschedule, type ReviewGrade, type ReviewSchedule } from "../../../backend/src/flashcards/sm2";

const fresh: ReviewSchedule = { repetitions: 0, easeFactor: 2.5, intervalDays: 0 };

// Single steps from states chosen to hit the edges: the fixed first two intervals, the floor, a lapse, and exact halves in
// `interval * ease` (12.5, 17.5, 22.5, 7.5), which Math.round takes up and Python's round() takes to even.
const states: ReviewSchedule[] = [
  fresh,
  { repetitions: 1, easeFactor: 2.5, intervalDays: 1 },
  { repetitions: 2, easeFactor: 2.5, intervalDays: 6 },
  { repetitions: 3, easeFactor: 2.5, intervalDays: 5 },
  { repetitions: 3, easeFactor: 2.5, intervalDays: 7 },
  { repetitions: 3, easeFactor: 2.5, intervalDays: 9 },
  { repetitions: 3, easeFactor: 2.5, intervalDays: 3 },
  { repetitions: 4, easeFactor: 2.6, intervalDays: 15 },
  { repetitions: 4, easeFactor: 1.3, intervalDays: 10 },
  { repetitions: 5, easeFactor: 2.3, intervalDays: 40 },
  { repetitions: 9, easeFactor: 1.4200000000000002, intervalDays: 83 },
];
const steps = states.flatMap((state) =>
  ([0, 1, 2, 3, 4, 5] as ReviewGrade[]).map((grade) => ({ state, grade, next: reschedule(state, grade) })),
);

// Whole sequences from a new card, recording every state on the way.
const gradeSequences: ReviewGrade[][] = [
  [4, 4, 4, 4, 4, 4, 4],
  [5, 5, 5, 5, 5, 5, 5, 5],
  [3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3],
  [4, 5, 3, 2, 5, 4, 0, 5, 5, 3, 4, 4, 1, 5, 4],
  [5, 4, 5, 3, 5, 4, 5, 3, 3, 4, 5, 5, 5, 4, 3, 5],
];
const sequences = gradeSequences.map((grades) => {
  let state = fresh;
  const states: ReviewSchedule[] = [];
  for (const grade of grades) {
    state = reschedule(state, grade);
    states.push(state);
  }
  return { grades, states };
});

const due = [
  ["2026-03-01T09:30:00.000Z", 6],
  ["2026-03-29T23:59:59.999Z", 1],
  ["2026-10-24T12:00:00.123Z", 38],
  ["2028-02-28T00:00:00.000Z", 2],
  ["2026-11-12T10:00:00.001Z", 0],
].map(([reviewedAt, days]) => ({ reviewedAt, days, due: dueAfter(new Date(reviewedAt as string), days as number).toISOString() }));

writeFileSync(resolve(__dirname, "../fixtures/ts_sm2.json"), JSON.stringify({ steps, sequences, due }, null, 1) + "\n");

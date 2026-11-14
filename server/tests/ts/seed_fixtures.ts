// cd backend && npx tsx ../server/tests/ts/seed_fixtures.ts > ../server/src/tessera/seed_data.json
import { SEED_PUBLISHERS, SEED_CONNECTORS, SEED_STORIES } from "../../../backend/src/seedData/corpus";
import { seedAnnotationsFor } from "../../../backend/src/seedData/annotations";
import { SEED_GRAPH_ARTICLES } from "../../../backend/src/seedData/graph";
import { seedCoverImagePng } from "../../../backend/src/seedData/coverImage";

console.log(JSON.stringify({
  publishers: SEED_PUBLISHERS,
  connectors: SEED_CONNECTORS,
  stories: SEED_STORIES,
  annotations: Object.fromEntries(SEED_STORIES.flatMap(s => s.articles.map(a => [a.url, seedAnnotationsFor(a)]))),
  graphArticles: SEED_GRAPH_ARTICLES,
  coverImagePng: seedCoverImagePng().toString("base64"),
}, null, 2));

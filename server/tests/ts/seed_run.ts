// Called by test_seed_parity.py on an empty Testcontainers database, never the reference.
import "../../../backend/node_modules/reflect-metadata";
import { AppDataSource } from "../../../backend/src/data-source";
import { seedAll } from "../../../backend/src/seed";

async function main() {
  if (!new URL(process.env.DATABASE_URL!).pathname.startsWith("/tessera_t_")) {
    throw new Error("Only disposable test databases may be seeded");
  }
  await AppDataSource.initialize();
  try {
    await AppDataSource.runMigrations();
    await seedAll();
  } finally {
    await AppDataSource.destroy();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });

from alembic import context
from sqlalchemy import Connection, create_engine, pool

from tessera.db.engine import database_url, to_sqlalchemy_url
from tessera.db.guards import refuse_if_typeorm_ahead, refuse_reference_database

config = context.config

if context.is_offline_mode():
    raise RuntimeError("Offline (--sql) mode is not supported: the guards need a live database.")

url = to_sqlalchemy_url(config.attributes["url"]) if "url" in config.attributes else database_url()
refuse_reference_database(url)


def run_migrations(connection: Connection) -> None:
    refuse_if_typeorm_ahead(connection)
    context.configure(connection=connection, target_metadata=None)
    current, head = context.get_context().get_current_revision(), context.script.get_current_head()
    if current is not None and current > head:  # the revisions are numbers, counted up
        # A rollback: this release's `alembic upgrade head` meets the newer one's schema, on which it can run (ADR-0044).
        print(f"the database is at {current}, newer than this release's {head}: left as it is")
        return
    with context.begin_transaction():
        context.run_migrations()


if "connection" in config.attributes:
    run_migrations(config.attributes["connection"])
else:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.begin() as connection:
        run_migrations(connection)

from alembic import context

from arcticflow.db import database_url, engine
from arcticflow.monitoring import pilot_log  # Register the pilot table on the shared metadata.
from arcticflow.monitoring.carrier_ledger import records

metadata = records.metadata

if context.is_offline_mode():
    context.configure(url=database_url, target_metadata=metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata)
        with context.begin_transaction():
            context.run_migrations()

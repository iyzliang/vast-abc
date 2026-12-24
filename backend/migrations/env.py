from alembic import context

from app import models  # noqa: F401
from app.db import Base, engine
from app.jobs import models as job_models  # noqa: F401
from app.learning import models as learning_models  # noqa: F401

if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
else:
    connection = engine.connect()
    context.configure(connection=connection, target_metadata=Base.metadata)

try:
    with context.begin_transaction():
        context.run_migrations()
finally:
    if not context.is_offline_mode():
        connection.close()

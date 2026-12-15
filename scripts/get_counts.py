import os
from sqlalchemy import create_engine, MetaData, text
from sqlalchemy.orm import sessionmaker

db_url = os.environ["DATABASE_URL"]
engine = create_engine(db_url)
metadata = MetaData()
metadata.reflect(bind=engine)

print("Tables with data:")
for table_name in metadata.tables:
    with engine.connect() as conn:
        count = conn.execute(text(f"SELECT COUNT(*) FROM {table_name}")).scalar()
        if count > 0:
            print(f"{table_name}: {count}")

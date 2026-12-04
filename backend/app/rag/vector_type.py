"""A column type for embeddings that works on both databases we support.

* PostgreSQL: a native pgvector `vector` column, so similarity search runs
  inside the database (`<=>` is cosine distance) and can use an index.
* SQLite (local development): raw float32 bytes; search.py loads the
  candidates and computes cosine similarity with numpy.

Values come back as numpy float32 arrays on both.
"""

from typing import Any

import numpy as np
from pgvector.sqlalchemy import Vector
from sqlalchemy import LargeBinary
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator, TypeEngine


class EmbeddingType(TypeDecorator[Any]):
    impl = LargeBinary
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            # No fixed dimension, so any embedding model works. A fixed size is
            # needed for an HNSW index; add one when a collection grows large.
            return dialect.type_descriptor(Vector())
        return dialect.type_descriptor(LargeBinary())

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        array = np.asarray(value, dtype=np.float32)
        return array if dialect.name == "postgresql" else array.tobytes()

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return np.asarray(value, dtype=np.float32)
        return np.frombuffer(value, dtype=np.float32)

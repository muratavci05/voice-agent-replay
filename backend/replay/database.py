from dataclasses import dataclass, field

import psycopg
from psycopg import Connection, IsolationLevel
from psycopg.rows import DictRow, dict_row


@dataclass(frozen=True)
class Database:
    dsn: str = field(repr=False)

    def connect(self) -> Connection[DictRow]:
        connection = psycopg.connect(
            self.dsn,
            row_factory=dict_row,
            connect_timeout=5,
        )
        # A waiter must see the previous writer's operation in its next statement.
        connection.isolation_level = IsolationLevel.READ_COMMITTED
        return connection

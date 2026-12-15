# Architecture

PyQt5 presents state from independent printer workers using Qt signals. The hardware and simulated transports share a narrow interface. A controller interprets observations and gates operations. Camera streaming and model preparation run independently of printer workers.

SQLite will own the printer registry and queue. A durable reservation precedes any print start. Explicit operator reconciliation resolves ambiguous delivery. Demo and hardware use separate data directories.

# Changelog

All notable changes to `pare-sql` will be documented in this file.

## [Unreleased]

## [0.1.0] - 2026-12-19
- Initial release of `pare-sql` with zero required runtime dependencies (optional `sqlglot` extra).
- Stdlib SQL lexer and structural parser supporting ANSI + Postgres/SQLite/DuckDB/Snowflake view and CTE syntax.
- `dag/import-cycle` detection across cross-file views and intra-query CTEs (with `WITH RECURSIVE` support).
- `dedup/duplicate-cte` and `dedup/duplicate-subquery` cross-file structural deduplication.
- `hygiene/tautological-check`, `hygiene/duplicate-case-branch`, and `hygiene/duplicate-union-branch` static SQL hygiene rules.
- Full `pare-spec` v0.1 contract support (`pare.toml`, immutable `[governance]` locks, `-- pare:` directives, `-- /// pare` metadata blocks, canonical JSON envelope, and `pare-sql skill install`).

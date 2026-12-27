# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Entries from `1.2.0` onward are generated automatically by
[release-please](https://github.com/googleapis/release-please) from Conventional Commit messages on `main`.
The `0.1.0` – `1.1.0` entries below were reconstructed by hand from Git history, because the project had no
tags, releases, or changelog before `1.1.0`.

## [1.14.0](https://github.com/GoodbyePlanet/semcode/compare/v1.13.5...v1.14.0) (2026-12-27)


### Features

* Milvus vector store backend ([#218](https://github.com/GoodbyePlanet/semcode/issues/218)) ([c7621d2](https://github.com/GoodbyePlanet/semcode/commit/c7621d28037f9fb9fbaec550c51fcd4abb1319a4))
* PostgreSQL + pgvector vector store backend ([#216](https://github.com/GoodbyePlanet/semcode/issues/216)) ([902a047](https://github.com/GoodbyePlanet/semcode/commit/902a047c94fa6b0a8a424d7636ade882c1ff948e)), refs [#178](https://github.com/GoodbyePlanet/semcode/issues/178)
* run semcode on PostgreSQL + pgvector with Docker ([#217](https://github.com/GoodbyePlanet/semcode/issues/217)) ([469fb6a](https://github.com/GoodbyePlanet/semcode/commit/469fb6a05eadbfbf7a95cc47364e9ee623371e85))


### Code Refactoring

* vector store abstraction behind VECTOR_STORE ([#213](https://github.com/GoodbyePlanet/semcode/issues/213)) ([01f696b](https://github.com/GoodbyePlanet/semcode/commit/01f696b34eda6d210cbbaf5829e44580f625441d))

## [1.13.5](https://github.com/GoodbyePlanet/semcode/compare/v1.13.4...v1.13.5) (2026-12-27)


### Dependencies

* bump the dependencies group across 1 directory with 5 updates ([#211](https://github.com/GoodbyePlanet/semcode/issues/211)) ([cb5120a](https://github.com/GoodbyePlanet/semcode/commit/cb5120ab871a88066824916d56e9c20c79a5fed2))

## [1.13.4](https://github.com/GoodbyePlanet/semcode/compare/v1.13.3...v1.13.4) (2026-12-27)


### Bug Fixes

* support tree-sitter-c-sharp 0.25 in the C# parser ([#209](https://github.com/GoodbyePlanet/semcode/issues/209)) ([dd32988](https://github.com/GoodbyePlanet/semcode/commit/dd32988c9a0bedb7a62c7212e121dbc457ffe995))

## [1.13.3](https://github.com/GoodbyePlanet/semcode/compare/v1.13.2...v1.13.3) (2026-12-18)


### Dependencies

* bump the dependencies group with 4 updates ([#206](https://github.com/GoodbyePlanet/semcode/issues/206)) ([2a1d91e](https://github.com/GoodbyePlanet/semcode/commit/2a1d91e7282120e1ff4a3ff10c7fcd69e22f72fd))

## [1.13.2](https://github.com/GoodbyePlanet/semcode/compare/v1.13.1...v1.13.2) (2026-12-16)


### Dependencies

* bump the dependencies group with 3 updates ([#204](https://github.com/GoodbyePlanet/semcode/issues/204)) ([3857f0a](https://github.com/GoodbyePlanet/semcode/commit/3857f0ae2eaa6f6228fae142ca57d1a27ae461f6))

## [1.13.1](https://github.com/GoodbyePlanet/semcode/compare/v1.13.0...v1.13.1) (2026-12-07)


### Performance Improvements

* pipeline git history indexing with batched, bounded writes ([#202](https://github.com/GoodbyePlanet/semcode/issues/202)) ([30af977](https://github.com/GoodbyePlanet/semcode/commit/30af977f4ed6a922cb684173a8ae43f9071c5b13)), closes [#132](https://github.com/GoodbyePlanet/semcode/issues/132)

## [1.13.0](https://github.com/GoodbyePlanet/semcode/compare/v1.12.0...v1.13.0) (2026-12-05)


### Features

* make claude-otel launcher for per-session Claude Code telemetry ([#199](https://github.com/GoodbyePlanet/semcode/issues/199)) ([aa83879](https://github.com/GoodbyePlanet/semcode/commit/aa838795d181f81a3da9e6e498510696306cdd37))

## [1.12.0](https://github.com/GoodbyePlanet/semcode/compare/v1.11.0...v1.12.0) (2026-12-05)


### Features

* Claude Code telemetry setup and agent-side dashboard row ([#196](https://github.com/GoodbyePlanet/semcode/issues/196)) ([04f8d64](https://github.com/GoodbyePlanet/semcode/commit/04f8d64acaf0d296d397a88c4b26c517ea1b100e))

## [1.11.0](https://github.com/GoodbyePlanet/semcode/compare/v1.10.0...v1.11.0) (2026-12-05)


### Features

* indexing telemetry (run spans, file outcomes, history counts) ([#194](https://github.com/GoodbyePlanet/semcode/issues/194)) ([4df2e12](https://github.com/GoodbyePlanet/semcode/commit/4df2e12a4270b84035f9f1d9a6fb787041c91421))

## [1.10.0](https://github.com/GoodbyePlanet/semcode/compare/v1.9.0...v1.10.0) (2026-12-04)


### Features

* embedding token, retry and retrieval telemetry ([#192](https://github.com/GoodbyePlanet/semcode/issues/192)) ([0971f97](https://github.com/GoodbyePlanet/semcode/commit/0971f973034ee2f68ccc480c0e81bb5fc584d474))

## [1.9.0](https://github.com/GoodbyePlanet/semcode/compare/v1.8.0...v1.9.0) (2026-12-04)


### Features

* local Grafana observability stack and dashboard ([#190](https://github.com/GoodbyePlanet/semcode/issues/190)) ([2102169](https://github.com/GoodbyePlanet/semcode/commit/2102169ee329f1ab3a8a2aa9d68526b08693002d))

## [1.8.0](https://github.com/GoodbyePlanet/semcode/compare/v1.7.2...v1.8.0) (2026-12-04)


### Features

* OpenTelemetry metrics for MCP tool calls ([#187](https://github.com/GoodbyePlanet/semcode/issues/187)) ([73c1fde](https://github.com/GoodbyePlanet/semcode/commit/73c1fde02dfa8023c8d9b585353f0f5ef58c404f))

## [1.7.2](https://github.com/GoodbyePlanet/semcode/compare/v1.7.1...v1.7.2) (2026-12-04)


### Dependencies

* bump the dependencies group with 4 updates ([#185](https://github.com/GoodbyePlanet/semcode/issues/185)) ([420d1c1](https://github.com/GoodbyePlanet/semcode/commit/420d1c1f0384290b18d5a6be182a3df37ef19df0))

## [1.7.1](https://github.com/GoodbyePlanet/semcode/compare/v1.7.0...v1.7.1) (2026-11-27)


### Dependencies

* bump the dependencies group with 5 updates ([#174](https://github.com/GoodbyePlanet/semcode/issues/174)) ([fe4f587](https://github.com/GoodbyePlanet/semcode/commit/fe4f587150af194e3e3d0562502bfb93762594a8))

## [1.7.0](https://github.com/GoodbyePlanet/semcode/compare/v1.6.1...v1.7.0) (2026-11-23)


### Features

* optional bearer-token auth for the HTTP server (MCP_AUTH_TOKEN) ([#172](https://github.com/GoodbyePlanet/semcode/issues/172)) ([fcd9b7f](https://github.com/GoodbyePlanet/semcode/commit/fcd9b7f5c3339b97402c5036c82a028498fe0917)), closes [#162](https://github.com/GoodbyePlanet/semcode/issues/162)

## [1.6.1](https://github.com/GoodbyePlanet/semcode/compare/v1.6.0...v1.6.1) (2026-11-22)


### Dependencies

* bump the dependencies group with 5 updates ([#170](https://github.com/GoodbyePlanet/semcode/issues/170)) ([0413df1](https://github.com/GoodbyePlanet/semcode/commit/0413df1e8922b53a9f7d3f15132b53309250655c))

## [1.6.0](https://github.com/GoodbyePlanet/semcode/compare/v1.5.0...v1.6.0) (2026-11-15)


### Features

* support Qdrant API key (QDRANT_API_KEY) ([#168](https://github.com/GoodbyePlanet/semcode/issues/168)) ([ea2d09c](https://github.com/GoodbyePlanet/semcode/commit/ea2d09c2d076bdbd674310a3d775a6d8e96eca4c)), closes [#163](https://github.com/GoodbyePlanet/semcode/issues/163)

## [1.5.0](https://github.com/GoodbyePlanet/semcode/compare/v1.4.6...v1.5.0) (2026-11-14)


### Features

* support GitLab as a code source ([#165](https://github.com/GoodbyePlanet/semcode/issues/165)) ([c0a03b1](https://github.com/GoodbyePlanet/semcode/commit/c0a03b1e7ee019216a0a363423309f1c55f9620d))

## [1.4.6](https://github.com/GoodbyePlanet/semcode/compare/v1.4.5...v1.4.6) (2026-11-14)


### Bug Fixes

* publish container ports on loopback only ([#161](https://github.com/GoodbyePlanet/semcode/issues/161)) ([80c5f4b](https://github.com/GoodbyePlanet/semcode/commit/80c5f4bfa1c2048c8ae8e02a5932150e725d7d3d)), closes [#140](https://github.com/GoodbyePlanet/semcode/issues/140)

## [1.4.5](https://github.com/GoodbyePlanet/semcode/compare/v1.4.4...v1.4.5) (2026-11-14)


### Dependencies

* bump the dependencies group with 4 updates ([#159](https://github.com/GoodbyePlanet/semcode/issues/159)) ([4e1315e](https://github.com/GoodbyePlanet/semcode/commit/4e1315e0179075eca41f326001416a8b778548b8))

## [1.4.4](https://github.com/GoodbyePlanet/semcode/compare/v1.4.3...v1.4.4) (2026-11-11)


### Dependencies

* Bump the dependencies group with 6 updates ([#157](https://github.com/GoodbyePlanet/semcode/issues/157)) ([a2a0368](https://github.com/GoodbyePlanet/semcode/commit/a2a0368e7b29f8700c5263c8bd732266215cbd75))

## [1.4.3](https://github.com/GoodbyePlanet/semcode/compare/v1.4.2...v1.4.3) (2026-11-04)


### Dependencies

* Bump the dependencies group with 6 updates ([#154](https://github.com/GoodbyePlanet/semcode/issues/154)) ([5dd8606](https://github.com/GoodbyePlanet/semcode/commit/5dd8606c310a82c63b83d6d21223dfd3c7cd7000))

## [1.4.2](https://github.com/GoodbyePlanet/semcode/compare/v1.4.1...v1.4.2) (2026-10-28)


### Dependencies

* Bump the dependencies group with 2 updates ([a5361d2](https://github.com/GoodbyePlanet/semcode/commit/a5361d29e3eff44824d5c6a45258c2628596d8c7))

## [1.4.1](https://github.com/GoodbyePlanet/semcode/compare/v1.4.0...v1.4.1) (2026-10-21)


### Dependencies

* Bump the dependencies group across 1 directory with 8 updates ([4ea280e](https://github.com/GoodbyePlanet/semcode/commit/4ea280e51ad10405c95e53e48421b5c4137f22c5))

## [1.4.0](https://github.com/GoodbyePlanet/semcode/compare/v1.3.4...v1.4.0) (2026-10-20)


### Features

* allow custom OpenAI, Voyage and GitHub API URLs ([9edb697](https://github.com/GoodbyePlanet/semcode/commit/9edb697eb2528b03a306554d2c95549b3229d978))
* allow custom OpenAI, Voyage and GitHub API URLs ([9611a6b](https://github.com/GoodbyePlanet/semcode/commit/9611a6bc43800e58306076eb0ba199e4109b5b9b)), closes [#144](https://github.com/GoodbyePlanet/semcode/issues/144)

## [1.3.4](https://github.com/GoodbyePlanet/semcode/compare/v1.3.3...v1.3.4) (2026-10-20)


### Dependencies

* bump actions/deploy-pages from 4 to 5 ([73cafd9](https://github.com/GoodbyePlanet/semcode/commit/73cafd9d7748733e56ad36ba37616cec92d62aff))
* bump actions/setup-node from 4 to 6 ([c449fae](https://github.com/GoodbyePlanet/semcode/commit/c449fae0b5e5304a09fbbba7bd97f11ac26ef24c))
* bump actions/upload-pages-artifact from 3 to 5 ([1b77b7e](https://github.com/GoodbyePlanet/semcode/commit/1b77b7e3fbda6d7795a41bdd170fac9573317329))

## [1.3.3](https://github.com/GoodbyePlanet/semcode/compare/v1.3.2...v1.3.3) (2026-09-14)


### Bug Fixes

* retry GitHub 5xx and transport errors, not just rate limits ([a176217](https://github.com/GoodbyePlanet/semcode/commit/a17621760c7f814913499d17a5e6d32086fb474a))


### Performance Improvements

* batch symbols across files and fetch blobs concurrently ([899b10e](https://github.com/GoodbyePlanet/semcode/commit/899b10e3c17ed5075d5c42e1ed18f6d6a48ae0cc))
* overlap Qdrant writes across files within a batch ([34faefb](https://github.com/GoodbyePlanet/semcode/commit/34faefbe5b9e7ef61da487e32fac8459312e1838))
* parallelize the code indexing pipeline ([aded285](https://github.com/GoodbyePlanet/semcode/commit/aded285802a341c45c41775779db5f1b53e8f2c0))
* skip duplicate progress frames at an unchanged file count ([1aa873a](https://github.com/GoodbyePlanet/semcode/commit/1aa873aa1ebf45c6140c0c768d6d32c01007a94c))
* skip the per-file retry when a failed batch holds one file ([eb1c394](https://github.com/GoodbyePlanet/semcode/commit/eb1c394af56a43cbaa4707f80a99e6f291f9ca12))


### Code Refactoring

* expose provider batch_size on the EmbeddingProvider protocol ([ad9bbab](https://github.com/GoodbyePlanet/semcode/commit/ad9bbab17cf3c8f25cde0814ee864fa60d70b6a5))

## [1.3.2](https://github.com/GoodbyePlanet/semcode/compare/v1.3.1...v1.3.2) (2026-09-13)


### Bug Fixes

* share a single BM25 model between indexing and search ([a41cf7f](https://github.com/GoodbyePlanet/semcode/commit/a41cf7f3c5d7421b6ca8e9f0d9071ecda0868e02))
* share a single BM25 model between indexing and search ([70fa8f6](https://github.com/GoodbyePlanet/semcode/commit/70fa8f6e0d10064c16c9f6f6da0d38e57b8dd82c)), closes [#70](https://github.com/GoodbyePlanet/semcode/issues/70)

## [1.3.1](https://github.com/GoodbyePlanet/semcode/compare/v1.3.0...v1.3.1) (2026-09-12)


### Bug Fixes

* retry transient failures in jina (TEI) and ollama embedding providers ([57b4e43](https://github.com/GoodbyePlanet/semcode/commit/57b4e4374c22ebecc47b3e1dbaeda7f796dfc3b3))
* retry transient failures in jina (TEI) and ollama embedding providers ([fd6f6e2](https://github.com/GoodbyePlanet/semcode/commit/fd6f6e28a11d1736e50d2655e8ffee4a3d9a6dc2)), closes [#71](https://github.com/GoodbyePlanet/semcode/issues/71)

## [1.3.0](https://github.com/GoodbyePlanet/semcode/compare/v1.2.2...v1.3.0) (2026-09-12)


### Features

* support stateless HTTP mode for MCP server ([da2633b](https://github.com/GoodbyePlanet/semcode/commit/da2633bc8531f8fb9c208f6ba5b4f75885d27844))
* support stateless HTTP mode for MCP server ([70d59a5](https://github.com/GoodbyePlanet/semcode/commit/70d59a59542c4a5ebb4e92b6fd281d8b0d9c5806)), closes [#122](https://github.com/GoodbyePlanet/semcode/issues/122)

## [1.2.2](https://github.com/GoodbyePlanet/semcode/compare/v1.2.1...v1.2.2) (2026-09-11)


### Dependencies

* bump tree-sitter-language-pack in the dependencies group ([36640ee](https://github.com/GoodbyePlanet/semcode/commit/36640eebc315902d22bc4264e6af9bc7f4365c59))

## [1.2.1](https://github.com/GoodbyePlanet/semcode/compare/v1.2.0...v1.2.1) (2026-09-07)


### Bug Fixes

* drop package-name so merged release PRs get tagged ([878a63e](https://github.com/GoodbyePlanet/semcode/commit/878a63e710644ce52502caa9eecd8bd10e4b128f))
* drop package-name so merged release PRs get tagged ([1ec9013](https://github.com/GoodbyePlanet/semcode/commit/1ec90133a9084573883b0d62d615ad5e2c719017))

## [1.2.0](https://github.com/GoodbyePlanet/semcode/compare/v1.1.0...v1.2.0) (2026-09-07)


### Features

* add automated versioning and release process ([d4d56f1](https://github.com/GoodbyePlanet/semcode/commit/d4d56f1d5e2de3ed1119626f555250b61304dfbc))
* add automated versioning and release process ([8040613](https://github.com/GoodbyePlanet/semcode/commit/8040613a3f8944a6317894f8599ef28d9832bb8b)), closes [#111](https://github.com/GoodbyePlanet/semcode/issues/111)


### Dependencies

* Bump googleapis/release-please-action from 4 to 5 ([a8e1232](https://github.com/GoodbyePlanet/semcode/commit/a8e12321d62ec30fe17e180e6b467c4dc441456e))

## [1.1.0](https://github.com/GoodbyePlanet/semcode/compare/v1.0.0...v1.1.0) (2026-09-07)

The version number `1.1.0` was set in `pyproject.toml` on 2026-08-11 but never tagged. This entry covers
everything that landed between the `1.0.0` version bump (2026-05-06) and the first tagged release.

### ⚠ Notable changes

* **MCP 2.0 migration.** The server moved from FastMCP to `MCPServer` (`mcp >= 2.0.0`). Clients pinned to
  an `mcp` 1.x runtime need to upgrade.
* Embedding providers became pluggable and configurable, so the provider is now a deployment decision
  rather than a hardcoded one.

### Features

* migrate from FastMCP to `MCPServer` (mcp 2.0) ([310cff4](https://github.com/GoodbyePlanet/semcode/commit/310cff4))
* report `serverInfo.version` from package metadata, making `pyproject.toml` the single source of truth
  ([021de2b](https://github.com/GoodbyePlanet/semcode/commit/021de2b))
* add pluggable embedding providers — Jina, Voyage, OpenAI, Ollama ([02c39cd](https://github.com/GoodbyePlanet/semcode/commit/02c39cd))
* add Jina hosted API as an embedding provider ([33253e2](https://github.com/GoodbyePlanet/semcode/commit/33253e2)),
  narrowed to the `v2-base-code` and `code-embeddings` families ([206dd5e](https://github.com/GoodbyePlanet/semcode/commit/206dd5e))
* add 10/20/30/40s backoff on HTTP 429 for the Voyage and OpenAI providers ([8045fa9](https://github.com/GoodbyePlanet/semcode/commit/8045fa9))
* refactor the provider factory to be open for extension ([cd778ee](https://github.com/GoodbyePlanet/semcode/commit/cd778ee))
* add dynamic service registration and a GitHub Actions reindex example ([66d0727](https://github.com/GoodbyePlanet/semcode/commit/66d0727))
* expose `chunk_tier` as a search filter ([6532806](https://github.com/GoodbyePlanet/semcode/commit/6532806))
* **config:** derive the `EMBEDDING_MAX_CHARS` default from the provider context window ([9fec276](https://github.com/GoodbyePlanet/semcode/commit/9fec276))
* add architectural layer detection and business domain mapping to the architecture prompts ([eefd282](https://github.com/GoodbyePlanet/semcode/commit/eefd282))
* add a `system_design_overview` prompt ([d7b142b](https://github.com/GoodbyePlanet/semcode/commit/d7b142b))
* add parser support for the most popular languages ([acfe8a6](https://github.com/GoodbyePlanet/semcode/commit/acfe8a6))
* filter on service name only when searching code ([5a4f6e5](https://github.com/GoodbyePlanet/semcode/commit/5a4f6e5))

### Bug Fixes

* paginate GitHub trees on truncation, instead of silently dropping files ([85a43d0](https://github.com/GoodbyePlanet/semcode/commit/85a43d0))
* make dense-embedding truncation observable and configurable ([6d49e3f](https://github.com/GoodbyePlanet/semcode/commit/6d49e3f))
* preserve index entries when a parser fails, instead of purging them ([243bc61](https://github.com/GoodbyePlanet/semcode/commit/243bc61))
* upsert before deleting stale points, and take a per-service reindex lock ([2cdf49c](https://github.com/GoodbyePlanet/semcode/commit/2cdf49c))
* prune orphaned service data when a service is renamed in `config.yaml` ([b1c998d](https://github.com/GoodbyePlanet/semcode/commit/b1c998d)),
  and guard `prune_orphaned_services` against an empty config ([a1804a9](https://github.com/GoodbyePlanet/semcode/commit/a1804a9))
* validate `config.yaml` services with Pydantic and cache the parsed result ([c0304c2](https://github.com/GoodbyePlanet/semcode/commit/c0304c2))
* include annotations, HTTP route, package, and name in the BM25 text ([9675786](https://github.com/GoodbyePlanet/semcode/commit/9675786))
* close a recall gap and correct the mid-token and migration docs ([f781a77](https://github.com/GoodbyePlanet/semcode/commit/f781a77))
* over-fetch in `find_usages` so definition filtering doesn't shrink results ([d72ac7e](https://github.com/GoodbyePlanet/semcode/commit/d72ac7e))
* report unknown services by what the server can actually see ([25daa5b](https://github.com/GoodbyePlanet/semcode/commit/25daa5b))
* drive the Starlette lifespan ourselves for the SSE transport too ([b023f25](https://github.com/GoodbyePlanet/semcode/commit/b023f25))
* open the DB connection on server startup, not only on MCP client connect ([d591fbb](https://github.com/GoodbyePlanet/semcode/commit/d591fbb))
* pass raw bytes to the Dart and R parsers instead of a decoded `str` ([30c11ab](https://github.com/GoodbyePlanet/semcode/commit/30c11ab))
* fix the Dart and R parsers for tree-sitter language pack 1.9 ([724d01a](https://github.com/GoodbyePlanet/semcode/commit/724d01a))
* fix Docker and CI build hygiene issues ([2c608a2](https://github.com/GoodbyePlanet/semcode/commit/2c608a2))
* fix Jina embeddings request handling ([823a3fe](https://github.com/GoodbyePlanet/semcode/commit/823a3fe))
* minor style and consistency cleanups ([fc9ac10](https://github.com/GoodbyePlanet/semcode/commit/fc9ac10))

### Performance Improvements

* serve partial symbol lookup from a Qdrant full-text index ([6aa8472](https://github.com/GoodbyePlanet/semcode/commit/6aa8472))
* cache `get_code_context` file fetches by Git blob SHA ([9d06217](https://github.com/GoodbyePlanet/semcode/commit/9d06217))

### Code Refactoring

* rename `server/tools/admin.py` to `stats.py` ([86d36ce](https://github.com/GoodbyePlanet/semcode/commit/86d36ce))
* remove progress callbacks from the MCP tools, keeping them on the HTTP routes only ([348bea0](https://github.com/GoodbyePlanet/semcode/commit/348bea0))

### Documentation

* document the RAG ingestion, retrieval, and configuration model ([e1b5862](https://github.com/GoodbyePlanet/semcode/commit/e1b5862))
* add the blog series covering indexing flow, Qdrant payloads, and RRF
  ([ae88a4b](https://github.com/GoodbyePlanet/semcode/commit/ae88a4b), [dd45324](https://github.com/GoodbyePlanet/semcode/commit/dd45324), [c71482f](https://github.com/GoodbyePlanet/semcode/commit/c71482f))
* add a beginner-friendly RAG + semcode presentation ([31736b0](https://github.com/GoodbyePlanet/semcode/commit/31736b0))
* add `CLAUDE.md` for Claude Code guidance ([883d546](https://github.com/GoodbyePlanet/semcode/commit/883d546))

### Tests

* add coverage for `server/tools/*` and the `index_service` pipeline flow ([37e0dfa](https://github.com/GoodbyePlanet/semcode/commit/37e0dfa))

### Dependencies

* weekly grouped Dependabot updates across the `uv` and `github-actions` ecosystems
* hold back `tree-sitter-language-pack` 1.9.0 pending parser fixes ([84b4c77](https://github.com/GoodbyePlanet/semcode/commit/84b4c77))
* bump `cachetools`, `tree-sitter-language-pack`, `pydantic-settings`, `actions/checkout` (4 → 7),
  and `astral-sh/setup-uv` (v7)

### Continuous Integration

* add GitHub Actions CI, Dependabot, and a build badge ([77740da](https://github.com/GoodbyePlanet/semcode/commit/77740da))
* fix ruff lint and formatting across the repo ([e27699c](https://github.com/GoodbyePlanet/semcode/commit/e27699c)),
  and suppress `BLE001` for intentional broad-exception catches ([05cf135](https://github.com/GoodbyePlanet/semcode/commit/05cf135))

## [1.0.0](https://github.com/GoodbyePlanet/semcode/compare/v0.1.0...v1.0.0) (2026-05-06)

The project was renamed from `code-search-mcp` to **semcode** and the version set to `1.0.0`
([d2d2c50](https://github.com/GoodbyePlanet/semcode/commit/d2d2c50)). This entry covers the work that made
up that first feature-complete server.

### Features

* add BM25 sparse vectors and Reciprocal Rank Fusion for hybrid search ([12d82bc](https://github.com/GoodbyePlanet/semcode/commit/12d82bc))
* add optional Git history indexing into a separate `git_commits` collection ([c623d3e](https://github.com/GoodbyePlanet/semcode/commit/c623d3e)),
  extended to index diffs ([104d13d](https://github.com/GoodbyePlanet/semcode/commit/104d13d))
* add a `service_overview` MCP prompt ([180d712](https://github.com/GoodbyePlanet/semcode/commit/180d712))
* expose an HTTP endpoint for triggering reindex ([1a4c3a5](https://github.com/GoodbyePlanet/semcode/commit/1a4c3a5)),
  with progress reporting ([876b51c](https://github.com/GoodbyePlanet/semcode/commit/876b51c), [22a98ed](https://github.com/GoodbyePlanet/semcode/commit/22a98ed))
* add Tree-sitter parsers for Go ([052ac3f](https://github.com/GoodbyePlanet/semcode/commit/052ac3f)),
  TypeScript ([8e0ad35](https://github.com/GoodbyePlanet/semcode/commit/8e0ad35)),
  Markdown, Dockerfile and Docker Compose ([9473503](https://github.com/GoodbyePlanet/semcode/commit/9473503)),
  JSON ([b52f69e](https://github.com/GoodbyePlanet/semcode/commit/b52f69e)),
  HTML and CSS ([209bdc6](https://github.com/GoodbyePlanet/semcode/commit/209bdc6)),
  and XML ([edea704](https://github.com/GoodbyePlanet/semcode/commit/edea704))
* simplify `config.yaml` to repository selection and exclusions only ([88022c6](https://github.com/GoodbyePlanet/semcode/commit/88022c6))
* add the test setup ([9c79705](https://github.com/GoodbyePlanet/semcode/commit/9c79705))
* add a `Makefile` with dev convenience targets ([c41f71a](https://github.com/GoodbyePlanet/semcode/commit/c41f71a))
* release under the MIT license ([87e9977](https://github.com/GoodbyePlanet/semcode/commit/87e9977))

### Bug Fixes

* harden the indexing pipeline, GitHub client, and embedding provider ([576364a](https://github.com/GoodbyePlanet/semcode/commit/576364a))
* fix `get_context` for a file ([acbb916](https://github.com/GoodbyePlanet/semcode/commit/acbb916))
* fix indexing with a doubled root prefix ([4dbee16](https://github.com/GoodbyePlanet/semcode/commit/4dbee16))
* fix paths for Go services ([d0257fe](https://github.com/GoodbyePlanet/semcode/commit/d0257fe))

## 0.1.0 (2026-04-23)

* initial `code-search-mcp` scaffold: MCP server, Qdrant-backed symbol store, and the first Tree-sitter
  parsing pipeline ([d085d6d](https://github.com/GoodbyePlanet/semcode/commit/d085d6d))

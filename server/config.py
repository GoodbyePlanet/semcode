from __future__ import annotations

from typing import Any, Literal

import yaml
from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
    PrivateAttr,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings

VectorStoreName = Literal["qdrant", "pgvector", "milvus"]
SourceName = Literal["github", "gitlab"]
_SOURCE_LABELS: dict[str, str] = {"github": "GitHub", "gitlab": "GitLab"}


class ServiceConfig(BaseModel):
    name: str
    source: SourceName = "github"  # which git host the code is read from
    repo: str  # e.g. "myorg/catalog-service"
    ref: str = "main"  # branch, tag, or commit SHA
    root: str | None = None  # optional path prefix within the repo
    exclude: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _accept_github_aliases(cls, data: Any) -> Any:
        """Accept the legacy `github_repo`/`github_ref` keys as aliases of `repo`/`ref`."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for alias, field_name in (("github_repo", "repo"), ("github_ref", "ref")):
            if alias not in data:
                continue
            value = data.pop(alias)
            if field_name in data and data[field_name] != value:
                raise ValueError(
                    f"'{alias}' and '{field_name}' are both set with different values; "
                    f"use only '{field_name}'."
                )
            data[field_name] = value
        return data

    @property
    def source_label(self) -> str:
        """Human-readable source name for messages, e.g. "GitHub"."""
        return _SOURCE_LABELS[self.source]

    @property
    def github_repo(self) -> str:
        """Backward-compatible alias of `repo`."""
        return self.repo

    @property
    def github_ref(self) -> str:
        """Backward-compatible alias of `ref`."""
        return self.ref


EmbeddingsProviderName = Literal["jina", "jina-api", "voyage", "openai", "ollama"]

# Per-provider default embedding-text budget, derived from each provider's default
# model's max input token limit (verified against official docs), a ~3 chars/token
# ratio for code, and a ~10% safety margin so the preamble/signature never push the
# whole text over the model's true limit:
#   jina / jina-api (jina-embeddings-v2-base-code): 8,192 tokens
#   openai (text-embedding-3-large):                8,192 tokens
#   voyage (voyage-code-3):                         32,000 tokens
#   ollama (nomic-embed-text):                       2,048 tokens
# EMBEDDING_MAX_CHARS still overrides this per-provider default when set explicitly.
_PROVIDER_DEFAULT_MAX_CHARS: dict[str, int] = {
    "jina": 22000,
    "jina-api": 22000,
    "voyage": 86000,
    "openai": 22000,
    "ollama": 5500,
}
_FALLBACK_MAX_CHARS = 6000

# Matches `openssl rand -hex 16`; shorter tokens are too easy to guess or brute-force.
_MIN_AUTH_TOKEN_LEN = 32


class Settings(BaseSettings):
    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    embeddings_provider: EmbeddingsProviderName = Field(
        default="jina", alias="EMBEDDINGS_PROVIDER"
    )

    # Jina (TEI / self-hosted HuggingFace text-embeddings-inference)
    jina_url: str = Field(default="http://localhost:8087", alias="JINA_URL")
    jina_model: str = Field(
        default="jinaai/jina-embeddings-v2-base-code", alias="JINA_MODEL"
    )
    jina_dimensions: int = Field(default=768, alias="JINA_DIMENSIONS")

    # Jina AI (hosted API at api.jina.ai)
    jina_api_key: str = Field(default="", alias="JINA_API_KEY")
    jina_api_model: str = Field(
        default="jina-embeddings-v2-base-code", alias="JINA_API_MODEL"
    )
    jina_api_dimensions: int | None = Field(default=None, alias="JINA_API_DIMENSIONS")

    # Voyage AI
    voyage_api_key: str = Field(default="", alias="VOYAGE_API_KEY")
    voyage_url: str = Field(
        default="https://api.voyageai.com/v1/embeddings", alias="VOYAGE_URL"
    )
    voyage_model: str = Field(default="voyage-code-3", alias="VOYAGE_MODEL")
    voyage_dimensions: int | None = Field(default=None, alias="VOYAGE_DIMENSIONS")

    # OpenAI
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_url: str = Field(
        default="https://api.openai.com/v1/embeddings", alias="OPENAI_URL"
    )
    openai_embedding_model: str = Field(
        default="text-embedding-3-large", alias="OPENAI_EMBEDDING_MODEL"
    )
    openai_dimensions: int | None = Field(default=None, alias="OPENAI_DIMENSIONS")

    # Ollama
    ollama_url: str = Field(default="http://localhost:11434", alias="OLLAMA_URL")
    ollama_model: str = Field(default="nomic-embed-text", alias="OLLAMA_MODEL")
    ollama_dimensions: int | None = Field(default=None, alias="OLLAMA_DIMENSIONS")

    vector_store: VectorStoreName = Field(default="qdrant", alias="VECTOR_STORE")
    # The QDRANT_* names predate VECTOR_STORE and stay accepted.
    symbols_collection: str = Field(
        default="code_symbols",
        validation_alias=AliasChoices("SYMBOLS_COLLECTION", "QDRANT_COLLECTION"),
    )
    commits_collection: str = Field(
        default="git_commits",
        validation_alias=AliasChoices(
            "COMMITS_COLLECTION", "QDRANT_COMMITS_COLLECTION"
        ),
    )

    qdrant_url: str = Field(default="http://localhost:6333", alias="QDRANT_URL")
    # Required for Qdrant Cloud or any Qdrant started with service.api_key set.
    qdrant_api_key: SecretStr | None = Field(default=None, alias="QDRANT_API_KEY")

    @field_validator("qdrant_api_key", mode="before")
    @classmethod
    def _blank_qdrant_api_key_is_unset(cls, value: Any) -> Any:
        # An empty `QDRANT_API_KEY=` line in .env means "no key", not an empty header.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    # Required with VECTOR_STORE=pgvector: postgresql://user:password@host:5432/dbname
    pgvector_dsn: SecretStr | None = Field(default=None, alias="PGVECTOR_DSN")
    # Turn off behind PgBouncer in transaction mode, e.g. Supabase's or Neon's pooler.
    pgvector_prepared_statements: bool = Field(
        default=True, alias="PGVECTOR_PREPARED_STATEMENTS"
    )

    @field_validator("pgvector_dsn", mode="before")
    @classmethod
    def _blank_pgvector_dsn_is_unset(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    # Used with VECTOR_STORE=milvus.
    milvus_uri: str = Field(default="http://localhost:19530", alias="MILVUS_URI")
    # "user:password", or an API key for Zilliz Cloud. Unset means no authentication.
    milvus_token: SecretStr | None = Field(default=None, alias="MILVUS_TOKEN")
    milvus_db_name: str = Field(default="", alias="MILVUS_DB_NAME")

    @field_validator("milvus_token", mode="before")
    @classmethod
    def _blank_milvus_token_is_unset(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    # GitHub REST API root; set to https://<host>/api/v3 for GitHub Enterprise Server.
    github_api_url: str = Field(
        default="https://api.github.com", alias="GITHUB_API_URL"
    )
    # GitLab REST API root; set to https://<host>/api/v4 for a self-managed instance.
    gitlab_api_url: str = Field(
        default="https://gitlab.com/api/v4", alias="GITLAB_API_URL"
    )
    git_history_max_commits: int = Field(default=500, alias="GIT_HISTORY_MAX_COMMITS")

    # Max characters of a symbol's dense-embedding text. Budgeted against the WHOLE text
    # (metadata preamble + signature + docstring + source), not just source. Defaults to
    # a provider-aware value (see _PROVIDER_DEFAULT_MAX_CHARS) so large-context providers
    # aren't truncated down to the smallest-context provider's budget. Set explicitly to
    # override the derived default for any provider.
    embedding_max_chars: int | None = Field(default=None, alias="EMBEDDING_MAX_CHARS")

    @model_validator(mode="after")
    def _apply_default_embedding_max_chars(self) -> Settings:
        if self.embedding_max_chars is None:
            self.embedding_max_chars = _PROVIDER_DEFAULT_MAX_CHARS.get(
                self.embeddings_provider, _FALLBACK_MAX_CHARS
            )
        return self

    mcp_transport: Literal["streamable-http", "sse", "stdio"] = Field(
        default="streamable-http", alias="MCP_TRANSPORT"
    )
    mcp_host: str = Field(default="127.0.0.1", alias="MCP_HOST")
    mcp_port: int = Field(default=8090, alias="MCP_PORT")

    # Static bearer token for the HTTP app (MCP endpoint and /reindex*). Unset means
    # auth is off, as before. Inert with MCP_TRANSPORT=stdio, which has no HTTP layer.
    mcp_auth_token: SecretStr | None = Field(default=None, alias="MCP_AUTH_TOKEN")

    @field_validator("mcp_auth_token", mode="before")
    @classmethod
    def _blank_mcp_auth_token_is_unset(cls, value: Any) -> Any:
        # An empty `MCP_AUTH_TOKEN=` line in .env means "auth off", not a bad token.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("mcp_auth_token", mode="after")
    @classmethod
    def _reject_short_mcp_auth_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < _MIN_AUTH_TOKEN_LEN:
            raise ValueError(
                f"MCP_AUTH_TOKEN must be at least {_MIN_AUTH_TOKEN_LEN} characters; "
                "generate one with `openssl rand -hex 32`."
            )
        return value

    # Stateless mode creates a fresh transport per request instead of tracking MCP
    # sessions, so replicas can sit behind a plain round-robin load balancer with no
    # sticky sessions. On by default. Only the streamable-http transport supports it;
    # SSE is session-based by construction and its app factory has no such option,
    # and stdio has no HTTP layer at all — for those it is simply inert.
    mcp_stateless_http: bool = Field(default=True, alias="MCP_STATELESS_HTTP")

    @model_validator(mode="after")
    def _reject_stateless_on_unsupported_transport(self) -> Settings:
        # Defaulted-on is inert for non-streamable-http transports; only an explicit
        # opt-in that cannot be honoured is worth refusing to start over.
        if (
            "mcp_stateless_http" in self.model_fields_set
            and self.mcp_stateless_http
            and self.mcp_transport != "streamable-http"
        ):
            raise ValueError(
                "MCP_STATELESS_HTTP is only supported with MCP_TRANSPORT="
                f"'streamable-http' (got {self.mcp_transport!r})."
            )
        return self

    # get_code_context fetches file contents from GitHub. Contents are cached by git
    # blob SHA so repeated calls for the same file in a session are served locally.
    code_context_cache_size: int = Field(default=128, alias="CODE_CONTEXT_CACHE_SIZE")
    code_context_cache_ttl: float = Field(default=900.0, alias="CODE_CONTEXT_CACHE_TTL")

    # Records search query text (truncated) on OpenTelemetry retrieval spans. Off by
    # default: traces may go to a hosted backend. Tool results are never recorded.
    telemetry_capture_content: bool = Field(
        default=False, alias="TELEMETRY_CAPTURE_CONTENT"
    )

    config_path: str = Field(default="./config.yaml", alias="CONFIG_PATH")
    github_token: str = Field(default="", alias="GITHUB_TOKEN")
    # Optional for public GitLab projects; required for private ones.
    gitlab_token: str = Field(default="", alias="GITLAB_TOKEN")

    _services_cache: list[ServiceConfig] | None = PrivateAttr(default=None)

    def load_services(self) -> list[ServiceConfig]:
        if self._services_cache is None:
            self._services_cache = self._parse_services()
        return self._services_cache

    def _parse_services(self) -> list[ServiceConfig]:
        try:
            with open(self.config_path) as f:
                data = yaml.safe_load(f)
        except FileNotFoundError:
            return []
        except IsADirectoryError as exc:
            raise RuntimeError(
                f"CONFIG_PATH ({self.config_path!r}) is a directory, not a file. This "
                "usually means a Docker bind mount pointed at a config.yaml that doesn't "
                "exist on the host, which makes Docker create an empty directory there "
                "instead. Either create that file, or remove the mount."
            ) from exc

        services: list[ServiceConfig] = []
        seen_names: set[str] = set()
        for i, svc in enumerate((data or {}).get("services", [])):
            try:
                service = ServiceConfig(**svc)
            except (TypeError, ValidationError) as exc:
                raise RuntimeError(
                    f"CONFIG_PATH ({self.config_path!r}) has an invalid service entry "
                    f"at index {i}: {exc}"
                ) from exc
            if service.name in seen_names:
                raise RuntimeError(
                    f"CONFIG_PATH ({self.config_path!r}) defines service "
                    f"{service.name!r} more than once. Service names must be unique."
                )
            seen_names.add(service.name)
            services.append(service)
        return services


settings = Settings()

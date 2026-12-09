from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://copilot:copilot@localhost:5432/copilot"
    dedup_cooldown_minutes: int = 30
    api_key: str = "change-me"
    backend: str = "stub"  # stub = fake evidence/LLM; live = kubectl evidence + real LLM (diagnosis + a recommended fix; nothing is executed)
    kube_context: str | None = None
    # When set, the agent reads the cluster through the MCP server instead of in-process kubectl
    mcp_k8s_url: str | None = None
    mcp_k8s_token: str | None = None
    # Projected ServiceAccount token (rotates): read from this file on every call when set
    mcp_k8s_token_file: str | None = None
    # "spiffe": use this pod's SPIFFE ID (SPIRE) as the credential for the MCP server
    identity_mode: str = ""
    spiffe_mcp_audience: str = "kubeops-mcp"
    mcp_timeout_seconds: float = 30.0
    investigation_timeout_seconds: float = 120.0  # wall-clock limit per investigation; 0 = none
    # LLM (any LiteLLM model string, e.g. "anthropic/claude-sonnet-5-5", "openai/gpt-4o", "ollama/llama3.1")
    llm_model: str = "anthropic/claude-sonnet-5-5"
    llm_model_cheap: str = "anthropic/claude-haiku-5-5"
    llm_api_key: str | None = None
    llm_api_base: str | None = None
    llm_max_output_tokens: int = 1500
    llm_token_budget_per_incident: int = 60_000
    llm_timeout_seconds: int = 60
    # Langfuse tracing (optional)
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "http://localhost:3000"
    pipeline: str = "single"  # single = one reasoning step; multi = specialists + bounded diagnosis
    use_memory: bool = True  # recall and record past investigations (episodes)
    tenant_id: str = "default"


settings = Settings()

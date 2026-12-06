"""Configuration management using pydantic-settings for validation."""

from decimal import Decimal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings with environment variable validation."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Anthropic API Configuration
    anthropic_api_key: str = Field(
        ...,
        description="Anthropic API key for Claude 4.5 Sonnet",
        validation_alias="ANTHROPIC_API_KEY",
    )

    # Tavily API Configuration
    tavily_api_key: str = Field(
        ...,
        description="Tavily API key for web search",
        validation_alias="TAVILY_API_KEY",
    )

    # Model Configuration
    model_name: str = Field(
        default="claude-sonnet-4-5-20250929",
        description="Anthropic model identifier",
        validation_alias="ANTHROPIC_MODEL",
    )

    # Research Configuration
    max_research_iterations: int = Field(
        default=3,
        description="Maximum number of research-critic cycles",
        ge=1,
        le=10,
    )

    quality_threshold: float = Field(
        default=0.7,
        description="Minimum quality score (0-1) to proceed to writer",
        ge=0.0,
        le=1.0,
    )

    # Supabase Configuration (Optional - system works without it)
    supabase_url: str | None = Field(
        default=None,
        description="Supabase project URL",
        validation_alias="SUPABASE_URL",
    )

    supabase_key: str | None = Field(
        default=None,
        description="Supabase anon/service role API key",
        validation_alias="SUPABASE_KEY",
    )

    # Database Configuration
    enable_caching: bool = Field(
        default=True,
        description="Enable caching of research plans in Supabase",
        validation_alias="ENABLE_CACHING",
    )

    cache_ttl_hours: int = Field(
        default=24,
        description="Cache TTL in hours for research plans",
        ge=1,
        le=168,  # Max 1 week
        validation_alias="CACHE_TTL_HOURS",
    )

    # Execution: bounded verification concurrency (S1a). Set to 1 for serial rollback.
    verification_max_concurrency: int = Field(
        default=3,
        description="Max concurrent material-claim verification tasks",
        ge=1,
        le=8,
        validation_alias="VERIFICATION_MAX_CONCURRENCY",
    )

    # S1e: bounded source-level evidence extraction concurrency. Set to 1 for serial rollback.
    evidence_max_concurrency: int = Field(
        default=3,
        description="Max concurrent source evidence-extraction tasks",
        ge=1,
        le=8,
        validation_alias="EVIDENCE_MAX_CONCURRENCY",
    )

    # Opt1 / S1f profiling: bounded claim extract+validate concurrency. Default unchanged at 3.
    claim_processing_max_concurrency: int = Field(
        default=3,
        description="Max concurrent claim extract/validate tasks per phase",
        ge=1,
        le=8,
        validation_alias="CLAIM_PROCESSING_MAX_CONCURRENCY",
    )

    # S1b: skip LLM validation for exact-equivalent already-accepted claims.
    claim_prevalidate_exact_dedup: bool = Field(
        default=True,
        description="Skip redundant LLM claim validation for exact-normalized duplicates",
        validation_alias="CLAIM_PREVALIDATE_EXACT_DEDUP",
    )

    # S1c: process only new sources/evidence/affected claims on Critic refine loops.
    # Set INCREMENTAL_REFINE=false for full-replay rollback / A/B.
    incremental_refine: bool = Field(
        default=True,
        description="Incremental Critic-loop processing (delta sources/evidence/claims)",
        validation_alias="INCREMENTAL_REFINE",
    )

    # LangSmith Observability Configuration
    langchain_project: str = Field(
        default="the-oracle",
        description="LangSmith project name for tracing",
        validation_alias="LANGCHAIN_PROJECT",
    )

    environment: str = Field(
        default="local-dev",
        description="Environment identifier (local-dev, staging, production)",
        validation_alias="ENVIRONMENT",
    )

    # Sports ingest. Unset token leaves POST /sports/ingest open for local use.
    # Set SPORTS_INGEST_TOKEN before exposing that route.
    # THE_ODDS_API_KEY is optional and is read only by the dry-run adapter.
    sports_ingest_token: str | None = Field(
        default=None,
        description="Shared secret for POST /sports/ingest. Unset allows local calls.",
        validation_alias="SPORTS_INGEST_TOKEN",
    )
    sports_quote_max_age_seconds: int = Field(
        default=1800,
        description="Age after which a stored quote is not current",
        ge=60,
        le=86_400,
        validation_alias="SPORTS_QUOTE_MAX_AGE_SECONDS",
    )
    the_odds_api_key: str | None = Field(
        default=None,
        description="Optional key for one dry-run against the-odds-api.com. Never logged.",
        validation_alias="THE_ODDS_API_KEY",
    )
    odds_credit_floor: int = Field(
        default=25,
        description=(
            "Odds API credits that are never spent. No tick, manual refresh, or checkpoint sends a request "
            "that would leave fewer than this many credits."
        ),
        ge=0,
        le=100_000,
        validation_alias="ODDS_CREDIT_FLOOR",
    )
    odds_max_retries: int = Field(
        default=1,
        description="Extra Odds API requests after a transport error or 5xx inside one tick.",
        ge=0,
        le=2,
        validation_alias="ODDS_MAX_RETRIES",
    )
    odds_retry_backoff_seconds: float = Field(
        default=5.0,
        description="Pause before an Odds API retry.",
        ge=0,
        le=60,
        validation_alias="ODDS_RETRY_BACKOFF_SECONDS",
    )
    nba_manual_refresh_cooldown_seconds: int = Field(
        default=600,
        description="A manual refresh is refused when any Odds API request was made this recently.",
        ge=0,
        le=86_400,
        validation_alias="NBA_MANUAL_REFRESH_COOLDOWN_SECONDS",
    )
    nba_checkpoint_minutes: str = Field(
        default="",
        description=(
            "Opt-in research checkpoints: comma-separated minutes before tip, for example `60,30`. "
            "Empty disables them. Minutes from 10 to 20 fall inside the normal window and cost nothing extra."
        ),
        validation_alias="NBA_CHECKPOINT_MINUTES",
    )
    nba_checkpoint_game_ids: str = Field(
        default="",
        description="Comma-separated official game ids to checkpoint. Empty means every game at that tip.",
        validation_alias="NBA_CHECKPOINT_GAME_IDS",
    )
    nba_checkpoint_credit_cap: int = Field(
        default=0,
        description="Total Odds API credits all checkpoints may spend. 0 disables checkpoints.",
        ge=0,
        le=10_000,
        validation_alias="NBA_CHECKPOINT_CREDIT_CAP",
    )
    kalshi_fee_multiplier: Decimal = Field(
        default=Decimal("1"),
        description=(
            "Assumed Kalshi taker-fee multiplier M in fee = M * 0.07 * C * P * (1 - P). The API's own value is "
            "not stored, so this is an estimate."
        ),
        gt=Decimal("0"),
        le=Decimal("10"),
        validation_alias="KALSHI_FEE_MULTIPLIER",
    )
    nba_schedule_url: str = Field(
        default="https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json",
        description="League schedule document. The synthetic NBA fixture is not a source.",
        validation_alias="NBA_SCHEDULE_URL",
    )
    kalshi_api_base: str = Field(
        default="https://external-api.kalshi.com/trade-api/v2",
        description="Official Kalshi trade API origin.",
        validation_alias="KALSHI_API_BASE",
    )
    kalshi_nba_series: str = Field(
        default="KXNBAGAME",
        description="Kalshi series whose contracts are NBA game winners.",
        validation_alias="KALSHI_NBA_SERIES",
    )


# Global settings instance
try:
    settings = Settings()
    
    # Warn if Supabase is not configured but caching is enabled
    if settings.enable_caching and (not settings.supabase_url or not settings.supabase_key):
        import warnings
        warnings.warn(
            "Supabase not configured but ENABLE_CACHING=true. "
            "Add SUPABASE_URL and SUPABASE_KEY to .env to enable caching.",
            UserWarning
        )
        settings.enable_caching = False  # Disable caching if Supabase not available
        
except Exception as e:
    import sys

    print(
        f"❌ Error loading configuration: {e}\n"
        "Please check your .env file format.\n"
        "Each line should be: KEY=value (no spaces around =)\n"
        "Example:\n"
        "ANTHROPIC_API_KEY=sk-ant-...\n"
        "TAVILY_API_KEY=tvly-...\n"
        "SUPABASE_URL=https://xxx.supabase.co (optional)\n"
        "SUPABASE_KEY=xxx (optional)\n",
        file=sys.stderr,
    )
    sys.exit(1)

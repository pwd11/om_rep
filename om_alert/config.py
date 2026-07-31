"""
运行时配置，从环境变量加载。

与 om_lineage 包的 Settings 保持 OM 连接字段兼容，
方便 AlertOMClient 直接转换并复用 om_lineage.om_client.OMClient。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    """解析布尔型环境变量"""
    value = os.getenv(name)
    return default if value is None else value.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """全局配置，所有字段可通过环境变量覆盖"""

    # ==================== OpenMetadata 连接 ====================
    om_host: str = "http://10.60.6.27:8585/api"
    om_jwt_token: str = "eyJraWQiOiJHYjM4OWEtOWY3Ni1nZGpzLWE5MmotMDI0MmJrOTQzNTYiLCJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJvcGVuLW1ldGFkYXRhLm9yZyIsInN1YiI6ImFkbWluIiwicm9sZXMiOlsiQWRtaW4iXSwiZW1haWwiOiJhZG1pbkBvcGVuLW1ldGFkYXRhLm9yZyIsImlzQm90IjpmYWxzZSwidG9rZW5UeXBlIjoiUEVSU09OQUxfQUNDRVNTIiwidXNlcm5hbWUiOiJhZG1pbiIsInByZWZlcnJlZF91c2VybmFtZSI6ImFkbWluIiwiaWF0IjoxNzg0MDIzODAyLCJleHAiOjE3ODkyMDc4MDJ9.RloDq_jDb-jD4yQZhJ6mVJKxUi1BQ7jj8ud6qBCJMAzdUIreUoMrpwVhEJ6hsYgpY88b6MQdniO3KYQqwdVmvE7tM8JK8MTkNkqPxbFXaE6YfqM9IHnB9ksSCcLRbR8d5gMyRtBYmFSDoaV5ReHeo5Y3kLfk6q_aHKtRuO4XQpfKSOviBhC8BnkNX08dCFlnrwDtTO-qNytcPhFQeCV8VpEvH84MnlxROcTk0YNtISIzbQQe9jhKgSg788BaiowDDp3oJpiFBUyq_oOCRhD8RNzvbXM5k8_U69Fo2BHlKGhqj55u6hveFqGO7fyTksx8bzF-zUprqwO_D4a44YgQTg"
    om_service_name: str = "hive-test"
    om_database_name: str = "default"

    # ==================== LLM 配置 ====================
    # API 类型: "internal" (内部网关, URL params 认证) / "openai" (标准 OpenAI 格式)
    llm_api_type: str = "internal"

    # --- internal 模式 (内部 AI 网关) ---
    llm_api_url: str = (
        "http://10.60.8.165:32195/datacenter-aigcrobot/"
        "client-api/ai_redirect/deepseek_official_chatcmpl"
    )
    llm_useriden: str = "charles.test"          # 用户标识
    llm_pwd: str = "1610"                       # API 密码
    llm_project: str = "demo"                   # 项目名
    llm_module: str = "chatest"                 # 模块名
    llm_function: str = "makejoke"              # 功能名

    # --- openai 模式 ---
    llm_base_url: str = ""          # LLM API 地址，例如 http://your-llm:8000/v1
    llm_api_key: str = ""           # API Key

    # --- 通用 ---
    llm_model: str = "deepseek-v4-flash"        # 模型名
    llm_temperature: float = 0.0                # 结构化输出建议用 0
    llm_reasoning_effort: str = "high"          # reasoning_effort 级别
    llm_enable_thinking: bool = True            # 是否启用 thinking

    # ==================== Webhook 配置 ====================
    webhook_host: str = "0.0.0.0"
    webhook_port: int = 8080

    # ==================== 告警行为 ====================
    max_lineage_depth: int = 3      # 血缘追溯最大深度
    monitor_config_path: str = "monitor_config.json"  # 监控规则配置文件

    # ==================== 目录路径 ====================
    report_dir: str = "reports"     # 报告输出目录
    state_dir: str = "state"        # 状态持久化目录

    @classmethod
    def from_env(cls) -> "Settings":
        """从环境变量加载配置，不存在则使用默认值"""
        return cls(
            # OM 连接
            om_host=os.getenv("OM_HOST", cls.om_host),
            om_jwt_token=os.getenv("OM_JWT_TOKEN", cls.om_jwt_token),
            om_service_name=os.getenv("OM_SERVICE_NAME", cls.om_service_name),
            om_database_name=os.getenv("OM_DATABASE_NAME", cls.om_database_name),
            # LLM
            llm_api_type=os.getenv("LLM_API_TYPE", cls.llm_api_type),
            llm_api_url=os.getenv("LLM_API_URL", cls.llm_api_url),
            llm_useriden=os.getenv("LLM_USERIDEN", cls.llm_useriden),
            llm_pwd=os.getenv("LLM_PWD", cls.llm_pwd),
            llm_project=os.getenv("LLM_PROJECT", cls.llm_project),
            llm_module=os.getenv("LLM_MODULE", cls.llm_module),
            llm_function=os.getenv("LLM_FUNCTION", cls.llm_function),
            llm_base_url=os.getenv("LLM_BASE_URL", cls.llm_base_url),
            llm_api_key=os.getenv("LLM_API_KEY", cls.llm_api_key),
            llm_model=os.getenv("LLM_MODEL", cls.llm_model),
            llm_temperature=float(os.getenv("LLM_TEMPERATURE", str(cls.llm_temperature))),
            llm_reasoning_effort=os.getenv("LLM_REASONING_EFFORT", cls.llm_reasoning_effort),
            llm_enable_thinking=_bool("LLM_ENABLE_THINKING", cls.llm_enable_thinking),
            # Webhook
            webhook_host=os.getenv("WEBHOOK_HOST", cls.webhook_host),
            webhook_port=int(os.getenv("WEBHOOK_PORT", str(cls.webhook_port))),
            # 告警
            max_lineage_depth=int(os.getenv("MAX_LINEAGE_DEPTH", str(cls.max_lineage_depth))),
            monitor_config_path=os.getenv("MONITOR_CONFIG_PATH", cls.monitor_config_path),
            # 目录
            report_dir=os.getenv("REPORT_DIR", cls.report_dir),
            state_dir=os.getenv("STATE_DIR", cls.state_dir),
        )

    def table_fqn(self, table_name: str) -> str:
        """
        补全表的全限定名 (Fully Qualified Name)。
        如果 table_name 已经以 service.database 开头则直接返回，
        否则补全为 service.database.table_name 格式。
        """
        prefix = f"{self.om_service_name}.{self.om_database_name}."
        return table_name if table_name.startswith(prefix) else f"{prefix}{table_name}"

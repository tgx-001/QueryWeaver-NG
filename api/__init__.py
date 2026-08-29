"""Text2SQL API package and process-wide dependency bootstrap."""

import os

from dotenv import load_dotenv

# 必须发生在任何子模块导入 LiteLLM 之前。LiteLLM 默认会在 import 阶段访问
# GitHub 下载模型价格表；离线/受限网络下该探测会吃掉首个请求的全部超时预算。
# 项目并不依赖实时价格，因此默认使用随包附带的本地表。显式进程环境或 .env
# 仍可通过设置 false 覆盖这一默认值。
load_dotenv()
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

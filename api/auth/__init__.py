"""auth 包导出的认证辅助函数。

此模块向应用暴露常用认证辅助函数，并保持包的公共 API 整洁。
"""

from .user_management import (
    ensure_user_in_organizations,
    update_identity_last_login,
    validate_user,
    token_required,
)
from .oauth_handlers import setup_oauth_handlers

__all__ = [
    "ensure_user_in_organizations",
    "update_identity_last_login",
    "validate_user",
    "token_required",
    "setup_oauth_handlers",
]

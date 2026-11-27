"""Error types with the four pieces the specification requires.

Every user-visible failure carries a category, the affected object, the next
step the user can take, and a redacted technical detail.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


_SECRET_PATTERNS = (
    re.compile(r"(?i)(password|passwd|passphrase)\s*[=:]\s*\S+"),
    re.compile(r"(?i)(otp|token|verification code)\s*[=:]\s*\S+"),
    re.compile(r"(?i)(api[_-]?key|authorization|bearer)\s*[=:]\s*\S+"),
    re.compile(r"(?i)(sk-[A-Za-z0-9_-]{8,})"),
)


def redact(text: str) -> str:
    """Remove credential-looking material before logging or showing details."""
    if not text:
        return ""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub(lambda m: m.group(0).split("=")[0].split(":")[0] + "=***", cleaned)
    return cleaned


@dataclass
class AppError(Exception):
    category: str
    message: str
    object: str = ""
    next_step: str = ""
    detail: str = ""
    retryable: bool = False
    meta: dict = field(default_factory=dict)

    def __str__(self) -> str:  # pragma: no cover - display only
        return self.message

    def user_text(self) -> str:
        parts = [self.message]
        if self.object:
            parts.append(f"对象：{self.object}")
        if self.next_step:
            parts.append(f"下一步：{self.next_step}")
        if self.detail:
            parts.append(f"技术细节：{redact(self.detail)}")
        return "\n".join(parts)

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "message": self.message,
            "object": self.object,
            "next_step": self.next_step,
            "detail": redact(self.detail),
            "retryable": self.retryable,
        }


class AuthRequired(AppError):
    def __init__(self, cluster_id: str, host: str, username: str, purpose: str = ""):
        super().__init__(
            category="auth_required",
            message=f"需要验证 {username}@{host}（{cluster_id}）",
            object=host,
            next_step="在弹出的认证窗口输入密码和手机上的 6 位超算动态令牌。",
            detail=purpose,
        )
        self.cluster_id = cluster_id
        self.host = host
        self.username = username
        self.purpose = purpose


class AuthenticationFailed(AppError):
    def __init__(self, host: str, reason: str = ""):
        super().__init__(
            category="authentication_failed",
            message=f"无法登录 {host}：认证未通过",
            object=host,
            next_step="重新输入密码与手机令牌；令牌被拒绝时请取当前有效动态码并检查手机时间。",
            detail=reason,
        )


class HostKeyUnknown(AppError):
    def __init__(self, host: str, fingerprint: str, key_type: str = ""):
        super().__init__(
            category="host_key_unknown",
            message=f"首次连接 {host}，需要核对主机指纹",
            object=host,
            next_step="与超算中心公布的主机指纹核对后再信任该主机。",
            detail=f"{key_type} {fingerprint}".strip(),
        )
        self.fingerprint = fingerprint
        self.key_type = key_type


class ClusterUnavailable(AppError):
    def __init__(self, host: str, detail: str = ""):
        super().__init__(
            category="network",
            message=f"无法连接 {host}，请检查校园网或 VPN",
            object=host,
            next_step="确认已接入校园网或学校 VPN，然后重新尝试。",
            detail=detail,
            retryable=True,
        )


class PreflightFailed(AppError):
    def __init__(self, issues: list[str]):
        super().__init__(
            category="preflight",
            message="预检未通过，无法提交",
            next_step="按提示修正表单或输入文件后重新预检。",
            detail="；".join(issues),
        )
        self.issues = issues


class ProviderError(AppError):
    def __init__(self, provider: str, message: str, detail: str = "", retryable: bool = False):
        super().__init__(
            category="provider",
            message=f"{provider}：{message}",
            object=provider,
            next_step="在“连接与设置”中检查密钥、模型 ID 和网络，然后重新测试。",
            detail=detail,
            retryable=retryable,
        )


class StoreClosedError(AppError):
    """Raised when a stale view touches a project that has already been closed.

    Switching projects closes the previous SQLite connection while callbacks from
    that project may still be queued on the UI thread; those callbacks must be
    dropped instead of surfacing ``sqlite3.ProgrammingError`` to the user.
    """

    def __init__(self, path: str = ""):
        super().__init__(
            category="project_closed",
            message="该项目已关闭",
            object=path,
            next_step="重新打开项目后再试。",
            detail="数据库连接已关闭，延迟到达的回调被忽略。",
            retryable=True,
        )


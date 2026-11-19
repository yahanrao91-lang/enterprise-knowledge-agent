"""通过认证后注入业务层的用户身份。"""

from dataclasses import dataclass

from enterprise_knowledge_agent.models.enums import UserRole


@dataclass(frozen=True)
class Principal:
    """不包含密码哈希、Token 或其他敏感字段的当前用户。"""

    user_id: int
    username: str
    display_name: str
    department: str
    role: UserRole
    token_version: int

    @property
    def is_admin(self) -> bool:
        return self.role == UserRole.ADMIN

    @property
    def is_support(self) -> bool:
        return self.role == UserRole.IT_SUPPORT

    @property
    def can_manage_all_tickets(self) -> bool:
        return self.role in {UserRole.IT_SUPPORT, UserRole.ADMIN}

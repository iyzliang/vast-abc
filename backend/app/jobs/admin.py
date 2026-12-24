"""仅供内部运维执行的授权命令，不提供 HTTP 入口。"""

from argparse import ArgumentParser

from sqlalchemy import select

from app.db import SessionLocal
from app.models import User

from .models import AIAccess, AIAccessChange


def main() -> None:
    parser = ArgumentParser(description="按用户编号开通、调整或撤销 AI 补全")
    parser.add_argument("user_no", help="设置页显示的用户编号")
    parser.add_argument("--operator", required=True, help="执行变更的管理员标识")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--limit", type=int, help="个人每日额度，0 表示只允许命中缓存")
    group.add_argument("--revoke", action="store_true", help="撤销 AI 权限")
    args = parser.parse_args()
    if not args.operator.strip() or (not args.revoke and not 0 <= args.limit < 2**31):
        parser.error("请检查管理员标识及每日额度。")
    with SessionLocal.begin() as db:
        user = db.scalar(
            select(User)
            .where(User.public_no == args.user_no, User.state == "active")
            .with_for_update()
        )
        if user is None:
            parser.error("未找到可用账号。")
        access = db.get(AIAccess, user.id)
        if access is None:
            access = AIAccess(user_id=user.id, enabled=False, daily_limit=0)
            db.add(access)
        previous = {"enabled": access.enabled, "daily_limit": access.daily_limit}
        access.enabled, access.daily_limit = not args.revoke, args.limit or 0
        current = {"enabled": access.enabled, "daily_limit": access.daily_limit}
        db.add(
            AIAccessChange(
                user_id=user.id, operator=args.operator.strip(), before=previous, after=current
            )
        )
    print(f"{args.user_no} {previous} -> {current}")


if __name__ == "__main__":
    main()

"""业务路由汇总：通用资源路由 + 灌装规格迁移专用路由。"""
from __future__ import annotations

from app.routers import resource, spec_migration

ROUTERS = [spec_migration, resource]

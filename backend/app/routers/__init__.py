"""业务路由汇总：通用资源路由 + 跨模块协同路由 + 避难场所状态协议路由。"""
from __future__ import annotations

from app.routers import cross_module, resource, shelter_protocol

# 顺序有意义：固定前缀的 shelter-protocol 必须排在 /api/{module} 动态路由之前，
# 否则 "/api/shelter-protocol/status" 会被当成模块 "shelter-protocol" 去查。
ROUTERS = [shelter_protocol, resource, cross_module]

"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

``followup`` 提供成对营养盐判据与赤潮跟进单的专用路径（如
``/api/red-tide-followups``），必须排在通用 ``resource`` 之前注册，
否则会被 ``/api/{module}/{entry_id}`` 动态路由抢先匹配。
"""
from __future__ import annotations

from app.routers import followup, resource, analysis, stats

ROUTERS = [followup, resource, analysis, stats]

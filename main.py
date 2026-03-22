"""
用户管理 RESTful API（FastAPI + 内存存储）

运行方式（在项目根目录）:
    uvicorn main:app --reload --host 0.0.0.0 --port 8000

交互式文档:
    http://127.0.0.1:8000/docs
"""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, EmailStr, Field

# ---------------------------------------------------------------------------
# 1. 应用实例：FastAPI 的入口，挂载路由与中间件
# ---------------------------------------------------------------------------
app = FastAPI(
    title="用户管理 API",
    description="内存存储的增删改查示例",
    version="1.0.0",
)

# ---------------------------------------------------------------------------
# 2. 内存“数据库”：进程内字典模拟持久化（重启后数据丢失）
#    key: 用户 id（整数），value: 用户记录字典
# ---------------------------------------------------------------------------
_users_store: dict[int, dict] = {}
# 自增主键：每创建一个新用户就 +1，保证 id 唯一
_next_user_id: int = 1


# ---------------------------------------------------------------------------
# 3. Pydantic 模型：定义请求/响应的 JSON 形状，并自动做校验与文档
# ---------------------------------------------------------------------------
class UserBase(BaseModel):
    """创建与更新时共有的字段。"""

    name: str = Field(..., min_length=1, description="显示名称")
    email: EmailStr = Field(..., description="邮箱")


class UserCreate(UserBase):
    """POST /users 请求体：新建用户时客户端提交的数据。"""


class UserUpdate(BaseModel):
    """PATCH /users/{id} 请求体：部分更新，字段均可选。"""

    name: Optional[str] = Field(None, min_length=1)
    email: Optional[EmailStr] = None


class UserResponse(UserBase):
    """统一返回给客户端的用户结构（含服务端分配的 id）。"""

    id: int = Field(..., description="用户唯一标识")

    # 让 Pydantic v2 从任意对象/字典构造时接受 ORM 风格字段
    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# 4. 辅助函数：封装对内存字典的读写，避免路由里散落重复逻辑
# ---------------------------------------------------------------------------
def _get_user_or_404(user_id: int) -> dict:
    """按 id 取用户；不存在则抛出 404，由 FastAPI 转成 JSON 错误响应。"""
    user = _users_store.get(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"用户 id={user_id} 不存在",
        )
    return user


# ---------------------------------------------------------------------------
# 5. REST 路由：URL + HTTP 方法 表达资源操作（CRUD）
# ---------------------------------------------------------------------------
@app.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="创建用户",
)
def create_user(payload: UserCreate) -> UserResponse:
    """
    C - Create：在内存中插入一条用户记录，返回 201 + 新资源。
    使用声明 global 修改模块级计数器 _next_user_id。
    """
    global _next_user_id

    new_id = _next_user_id
    _next_user_id += 1

    record = {"id": new_id, "name": payload.name, "email": str(payload.email)}
    _users_store[new_id] = record

    return UserResponse(**record)


@app.get("/users", response_model=list[UserResponse], summary="用户列表")
def list_users() -> list[UserResponse]:
    """R - Read（集合）：返回当前内存中所有用户。"""
    return [UserResponse(**u) for u in _users_store.values()]


@app.get(
    "/users/{user_id}",
    response_model=UserResponse,
    summary="获取单个用户",
)
def get_user(user_id: int) -> UserResponse:
    """R - Read（单个）：路径参数 user_id 由 FastAPI 自动解析为 int。"""
    row = _get_user_or_404(user_id)
    return UserResponse(**row)


@app.patch(
    "/users/{user_id}",
    response_model=UserResponse,
    summary="部分更新用户",
)
def update_user(user_id: int, payload: UserUpdate) -> UserResponse:
    """
    U - Update：只更新请求体里出现的字段；未传的字段保持原值。
    若两个字段都未提供，仍返回当前用户（也可按需改为 400）。
    """
    row = _get_user_or_404(user_id)

    data = payload.model_dump(exclude_unset=True)
    if not data:
        return UserResponse(**row)

    if "name" in data:
        row["name"] = data["name"]
    if "email" in data:
        row["email"] = str(data["email"])

    _users_store[user_id] = row
    return UserResponse(**row)


@app.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除用户",
)
def delete_user(user_id: int) -> None:
    """
    D - Delete：从内存字典移除；成功时返回 204 No Content（无响应体）。
    """
    _get_user_or_404(user_id)
    del _users_store[user_id]


# ---------------------------------------------------------------------------
# 6. 健康检查（可选）：便于负载均衡或本地确认服务已启动
# ---------------------------------------------------------------------------
@app.get("/", summary="根路径说明")
def root() -> dict:
    return {"message": "用户管理 API", "docs": "/docs"}

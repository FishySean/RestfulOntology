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
#    用户表：key 为用户 id，value 为用户记录字典
#    标签表：key 为标签 id，value 为 {"id", "name"}；标签名全局唯一便于引用
#    多对多关联：user_id -> 该用户拥有的 tag_id 集合（仅存关联，不重复存标签内容）
# ---------------------------------------------------------------------------
_users_store: dict[int, dict] = {}
_next_user_id: int = 1

_tags_store: dict[int, dict] = {}
_next_tag_id: int = 1
# 标签名 -> 标签 id，用于创建时查重、按名解析（可选扩展）
_tag_name_to_id: dict[str, int] = {}

# 用户拥有的标签（多对多的一边）；一个 tag_id 可出现在多个 user_id 下
_user_tag_ids: dict[int, set[int]] = {}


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


class TagCreate(BaseModel):
    """POST /tags：新建标签，name 在全局唯一。"""

    name: str = Field(..., min_length=1, description="标签名，如 admin、vip")


class TagResponse(BaseModel):
    """标签资源，供用户响应内嵌或标签接口单独返回。"""

    id: int = Field(..., description="标签唯一标识")
    name: str = Field(..., description="标签名")


class UserResponse(UserBase):
    """统一返回给客户端的用户结构（含 id 与当前挂载的标签列表）。"""

    id: int = Field(..., description="用户唯一标识")
    tags: list[TagResponse] = Field(default_factory=list, description="该用户拥有的标签")

    model_config = {"from_attributes": True}


class UserTagAttach(BaseModel):
    """POST /users/{id}/tags：把已有标签挂到用户上（可一次挂多个）。"""

    tag_ids: list[int] = Field(..., min_length=1, description="要关联的标签 id 列表")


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


def _get_tag_or_404(tag_id: int) -> dict:
    """按 id 取标签；不存在则 404。"""
    tag = _tags_store.get(tag_id)
    if tag is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"标签 id={tag_id} 不存在",
        )
    return tag


def _tag_rows_for_user(user_id: int) -> list[dict]:
    """根据多对多关联表，解析出某用户下的标签记录列表（按 id 排序，输出稳定）。"""
    ids = _user_tag_ids.get(user_id, set())
    rows = [_tags_store[tid] for tid in ids if tid in _tags_store]
    return sorted(rows, key=lambda r: r["id"])


def _user_to_response(row: dict) -> UserResponse:
    """把用户行转成 API 响应，并附上通过多对多关联查到的标签。"""
    uid = row["id"]
    tag_list = [TagResponse(**t) for t in _tag_rows_for_user(uid)]
    return UserResponse(
        id=row["id"],
        name=row["name"],
        email=row["email"],
        tags=tag_list,
    )


def _unlink_user_from_all_tags(user_id: int) -> None:
    """删除用户时：去掉该用户在多对多表中的所有边。"""
    _user_tag_ids.pop(user_id, None)


def _remove_tag_from_all_users(tag_id: int) -> None:
    """删除标签时：从每个用户的标签集合里移除该 tag_id。"""
    for uid in list(_user_tag_ids.keys()):
        _user_tag_ids[uid].discard(tag_id)
        if not _user_tag_ids[uid]:
            del _user_tag_ids[uid]


# ---------------------------------------------------------------------------
# 5. REST 路由：用户 URL + HTTP 方法 表达资源操作（CRUD）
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

    return _user_to_response(record)


@app.get("/users", response_model=list[UserResponse], summary="用户列表")
def list_users() -> list[UserResponse]:
    """R - Read（集合）：返回当前内存中所有用户（每人携带 tags 列表）。"""
    return [_user_to_response(u) for u in _users_store.values()]


@app.get(
    "/users/{user_id}",
    response_model=UserResponse,
    summary="获取单个用户",
)
def get_user(user_id: int) -> UserResponse:
    """R - Read（单个）：路径参数 user_id 由 FastAPI 自动解析为 int。"""
    row = _get_user_or_404(user_id)
    return _user_to_response(row)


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
        return _user_to_response(row)

    if "name" in data:
        row["name"] = data["name"]
    if "email" in data:
        row["email"] = str(data["email"])

    _users_store[user_id] = row
    return _user_to_response(row)


@app.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除用户",
)
def delete_user(user_id: int) -> None:
    """
    D - Delete：从内存字典移除；成功时返回 204 No Content（无响应体）。
    同时清理该用户与所有标签的多对多关联，避免悬挂引用。
    """
    _get_user_or_404(user_id)
    _unlink_user_from_all_tags(user_id)
    del _users_store[user_id]


# ---------------------------------------------------------------------------
# 5b. 标签资源与「用户-标签」多对多关联
# ---------------------------------------------------------------------------
@app.post(
    "/tags",
    response_model=TagResponse,
    status_code=status.HTTP_201_CREATED,
    summary="创建标签",
)
def create_tag(payload: TagCreate) -> TagResponse:
    """新建全局标签；同名返回 409，保证 name 可作为稳定业务键。"""
    global _next_tag_id

    key = payload.name.strip().lower()
    if key in _tag_name_to_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"标签名「{payload.name}」已存在",
        )

    new_id = _next_tag_id
    _next_tag_id += 1
    record = {"id": new_id, "name": payload.name.strip()}
    _tags_store[new_id] = record
    _tag_name_to_id[key] = new_id
    return TagResponse(**record)


@app.get("/tags", response_model=list[TagResponse], summary="标签列表")
def list_tags() -> list[TagResponse]:
    """返回内存中全部标签。"""
    rows = sorted(_tags_store.values(), key=lambda r: r["id"])
    return [TagResponse(**r) for r in rows]


@app.get("/tags/{tag_id}", response_model=TagResponse, summary="获取单个标签")
def get_tag(tag_id: int) -> TagResponse:
    row = _get_tag_or_404(tag_id)
    return TagResponse(**row)


@app.delete(
    "/tags/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除标签",
)
def delete_tag(tag_id: int) -> None:
    """删除标签，并删除所有用户与该标签的关联（多对多另一边自动断开）。"""
    row = _get_tag_or_404(tag_id)
    name_key = row["name"].strip().lower()
    _tag_name_to_id.pop(name_key, None)
    del _tags_store[tag_id]
    _remove_tag_from_all_users(tag_id)


@app.get(
    "/users/{user_id}/tags",
    response_model=list[TagResponse],
    summary="列出某用户的标签",
)
def list_tags_for_user(user_id: int) -> list[TagResponse]:
    """只读展示多对多关系中该用户一侧的标签集合。"""
    _get_user_or_404(user_id)
    return [TagResponse(**t) for t in _tag_rows_for_user(user_id)]


@app.post(
    "/users/{user_id}/tags",
    response_model=UserResponse,
    summary="给用户添加标签",
)
def attach_tags_to_user(user_id: int, payload: UserTagAttach) -> UserResponse:
    """
    在关联表里为用户追加 tag_ids（已有关联的 id 会被忽略，不报错）。
    任意一个 tag_id 不存在则 404，保证多对多只指向合法标签。
    """
    row = _get_user_or_404(user_id)
    for tid in payload.tag_ids:
        _get_tag_or_404(tid)

    bucket = _user_tag_ids.setdefault(user_id, set())
    bucket.update(payload.tag_ids)
    return _user_to_response(row)


@app.delete(
    "/users/{user_id}/tags/{tag_id}",
    response_model=UserResponse,
    summary="移除用户的某个标签",
)
def detach_tag_from_user(user_id: int, tag_id: int) -> UserResponse:
    """从多对多集合中去掉一条边；用户或标签不存在时 404。"""
    row = _get_user_or_404(user_id)
    _get_tag_or_404(tag_id)
    if user_id in _user_tag_ids:
        _user_tag_ids[user_id].discard(tag_id)
        if not _user_tag_ids[user_id]:
            del _user_tag_ids[user_id]
    return _user_to_response(row)


# ---------------------------------------------------------------------------
# 6. 健康检查（可选）：便于负载均衡或本地确认服务已启动
# ---------------------------------------------------------------------------
@app.get("/", summary="根路径说明")
def root() -> dict:
    return {"message": "用户管理 API", "docs": "/docs"}

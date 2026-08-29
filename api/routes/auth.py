"""text2sql API 的认证路由。"""
# pylint: disable=all

import hashlib
import hmac
import logging
import os
import re
import secrets

from pathlib import Path
from urllib.parse import urljoin

from authlib.integrations.starlette_client import OAuth

from fastapi import APIRouter, Request, HTTPException, status
from fastapi.responses import RedirectResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader, FileSystemBytecodeCache, select_autoescape
from starlette.config import Config
from pydantic import BaseModel

from api.auth.user_management import delete_user_token, ensure_user_in_organizations, validate_user
from api.extensions import db

# 从 graphs 路由导入 GENERAL_PREFIX
GENERAL_PREFIX = os.getenv("GENERAL_PREFIX")

# 路由器
auth_router = APIRouter(tags=["Authentication"])
TEMPLATES_DIR = str((Path(__file__).resolve().parents[1] / "../app/templates").resolve())

TEMPLATES_CACHE_DIR = "/tmp/jinja_cache"
os.makedirs(TEMPLATES_CACHE_DIR, exist_ok=True)  # ✅ 确保文件夹存在

templates = Jinja2Templates(
    env=Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        bytecode_cache=FileSystemBytecodeCache(
            directory=TEMPLATES_CACHE_DIR,
            pattern="%s.cache"
        ),
        auto_reload=True,
        autoescape=select_autoescape(['html', 'xml', 'j2'])
    )
)

templates.env.globals["google_tag_manager_id"] = os.getenv("GOOGLE_TAG_MANAGER_ID")

GOOGLE_AUTH = bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET"))
GITHUB_AUTH = bool(os.getenv("GITHUB_CLIENT_ID") and os.getenv("GITHUB_CLIENT_SECRET"))
EMAIL_AUTH = bool(os.getenv("EMAIL_AUTH_ENABLED", "").lower() in ["true", "1", "yes", "on"])

# ---- 认证配置辅助函数 ----
def _is_email_auth_enabled() -> bool:
    """通过环境变量检查邮箱认证是否已启用。"""
    return EMAIL_AUTH or not (GOOGLE_AUTH or GITHUB_AUTH)

def _is_google_auth_enabled() -> bool:
    """通过环境变量检查 Google OAuth 是否已启用。"""
    return GOOGLE_AUTH

def _is_github_auth_enabled() -> bool:
    """通过环境变量检查 GitHub OAuth 是否已启用。"""
    return GITHUB_AUTH

def _get_auth_config() -> dict:
    """获取用于模板的认证配置。"""
    return {
        "email_auth_enabled": _is_email_auth_enabled(),
        "google_auth_enabled": _is_google_auth_enabled(),
        "github_auth_enabled": _is_github_auth_enabled(),
    }

# 邮箱认证的数据模型
class EmailLoginRequest(BaseModel):
    """_summary_

    Args:
        BaseModel (_type_): _description_
    """
    email: str
    password: str

class EmailSignupRequest(BaseModel):
    """_summary_

    Args:
        BaseModel (_type_): _description_
    """
    firstName: str
    lastName: str
    email: str
    password: str
    confirmPassword: str

# ---- 密码工具 ----
def _hash_password(password: str) -> str:
    """使用带随机盐的 PBKDF2 对密码进行哈希。"""
    salt = os.urandom(32)
    password_hash = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 100000)
    return (salt + password_hash).hex()

def _verify_password(password: str, stored_password_hex: str) -> bool:
    """使用恒定时间比较来验证密码与其哈希是否匹配。"""
    try:
        stored_password = bytes.fromhex(stored_password_hex)
        salt = stored_password[:32]
        stored_hash = stored_password[32:]

        password_hash = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 100000)

        return hmac.compare_digest(password_hash, stored_hash)
    except (ValueError, TypeError):
        return False

def _sanitize_for_log(value: str) -> str:
    """通过移除回车符和换行符来净化用于日志记录的用户输入。"""
    if not isinstance(value, str):
        try:
            value = str(value)
        except Exception:  # pylint: disable=broad-exception-caught
            # 防御性处理：自定义的 __str__ 可能抛出异常。日志净化绝不能
            # 致命地中断认证流程，所以回退到一个安全占位符。
            return '<unprintable>'
    # 先移除回车符，再移除换行符。最后的 ``.replace('\n', '')``
    # 必须是(返回值)最外层包装的调用，以便 CodeQL 的日志注入净化器
    # (ReplaceLineBreaksSanitizer，它只识别第一个参数为 "\n" 或
    # "\r\n") 将返回值视为已被净化。
    return value.replace('\r', '').replace('\n', '')

def _validate_email(email: str) -> bool:
    """基本的邮箱验证。"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

async def _set_mail_hash(email: str, password_hash: str) -> bool:
    """在数据库中为用户设置邮箱哈希。"""
    try:
        # 净化用于日志记录的输入
        safe_email = _sanitize_for_log(email)

        # 创建新的邮箱身份与用户
        create_query = """
        MERGE (i:Identity {
            provider_user_id: $email,
            email: $email
        })
        SET i.password_hash = $password_hash
        RETURN i
        """

        records = await db.neo4j.run(
            create_query, email=email, password_hash=password_hash
        )

        if records:
            return True
        else:
            logging.error("Failed to set email hash for user: %s", safe_email)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, 
                detail="Internal server error"
            )

    except Exception as e:
        logging.error("Error setting email hash for user %s: %s", safe_email, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, 
            detail="Internal server error"
        )

async def _email_account_exists(email: str) -> bool:
    """若给定邮箱（任一 provider）已存在账户，则返回 True。

    有意不吞掉异常，以便调用方采取关闭式处理（将账户视为已存在 /
    中止注册），而不是签发会话令牌。
    """
    # 使用两个按标签作用域的查询的 UNION，使每一侧都命中 (label, email)
    # 索引并通过 LIMIT 1 短路。
    query = """
    MATCH (u:User {email: $email}) RETURN u AS account_node LIMIT 1
    UNION
    MATCH (i:Identity {email: $email}) RETURN i AS account_node LIMIT 1
    """
    records = await db.neo4j.run(query, email=email)
    return bool(records)

def _is_request_secure(request: Request) -> bool:
    """判断请求是否安全（HTTPS）。"""
    
    # 先检查 X-Forwarded-Proto（识别代理）
    forwarded_proto = request.headers.get("x-forwarded-proto")
    if forwarded_proto:
        return forwarded_proto == "https"
    
    # 回退到请求 URL 的协议
    return request.url.scheme == "https"

async def _authenticate_email_user(email: str, password: str):
    """认证一个邮箱用户。"""
    try:
        # 按邮箱查找用户
        query = """
        MATCH (i:Identity {provider: 'email', email: $email})-[:AUTHENTICATES]->(u:User)
        RETURN i, u
        """

        records = await db.neo4j.run(query, email=email)

        if not records:
            return False, "Invalid email or password"

        identity = records[0].get("i")
        user = records[0].get("u")
        identity_props = dict(identity) if identity is not None else {}
        user_props = dict(user) if user is not None else {}

        # 验证密码
        stored_password_hash = identity_props.get('password_hash')
        if not stored_password_hash or not _verify_password(password, stored_password_hash):
            return False, "Invalid email or password"

        # 更新最近登录时间
        update_query = """
        MATCH (i:Identity {provider: 'email', email: $email})
        SET i.last_login = timestamp()
        """
        await db.neo4j.run(update_query, email=email)

        logging.info("EMAIL USER AUTHENTICATED: email=%r", _sanitize_for_log(email))
        return True, {"identity": identity_props, "user": user_props}

    except Exception as e:
        logging.error("Error authenticating email user: %s", e)
        return False, "Internal error"

# ---- 邮箱认证路由 ----
@auth_router.post("/signup/email")
async def email_signup(request: Request, signup_data: EmailSignupRequest) -> JSONResponse:
    """处理邮箱/密码用户注册。"""
    try:
        # 检查邮箱认证是否已启用
        if not _is_email_auth_enabled():
            return JSONResponse(
                {"success": False, "error": "Email authentication is not enabled"},
                status_code=status.HTTP_403_FORBIDDEN
            )

        # 验证必填字段
        if not all([signup_data.firstName, signup_data.lastName,
                    signup_data.email, signup_data.password,
                    signup_data.confirmPassword]):
            return JSONResponse(
                {"success": False, "error": "All fields are required"},
                status_code=status.HTTP_400_BAD_REQUEST
            )

        first_name = signup_data.firstName.strip()
        last_name = signup_data.lastName.strip()
        email = signup_data.email.strip().lower()
        password = signup_data.password

        if password != signup_data.confirmPassword:
            return JSONResponse(
                {"success": False, "error": "Passwords do not match"},
                status_code=status.HTTP_400_BAD_REQUEST
            )

        # 验证邮箱格式
        if not _validate_email(email):
            return JSONResponse(
                {"success": False, "error": "Invalid email format"},
                status_code=status.HTTP_400_BAD_REQUEST
            )

        # 验证密码强度
        if len(password) < 8:
            return JSONResponse(
                {"success": False, "error": "Password must be at least 8 characters long"},
                status_code=status.HTTP_400_BAD_REQUEST
            )

        # 当该邮箱（在任一 provider 下）已存在账户时拒绝注册。此处为已有账户
        # 签发会话令牌会让攻击者在不掌握其密码的情况下接管该账户
        # （CVE-2026-10130，通过注册令牌签发绕过认证）。
        if await _email_account_exists(email):
            logging.info("Signup attempt for existing account: %s", _sanitize_for_log(email))
            return JSONResponse(
                {"success": False, "error": "An account with this email already exists"},
                status_code=status.HTTP_409_CONFLICT
            )

        api_token = secrets.token_urlsafe(32)
        # 创建组织关联
        success, user_info = await ensure_user_in_organizations(email, email,
                                            f"{first_name} {last_name}", "email", api_token)

        if not (success and user_info and user_info.get("new_identity")):
            # 创建失败（例如数据库错误）或与并发的注册竞争冲突。
            # 在这种情况下绝不签发令牌；清理任何已关联的令牌。
            logging.error("Failed to create new user during signup: %s",
                          _sanitize_for_log(email))
            await delete_user_token(api_token)
            return JSONResponse(
                {"success": False, "error": "Registration failed"},
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        logging.info("New user created: %s", _sanitize_for_log(email))

        # 哈希密码
        password_hash = _hash_password(password)

        # 设置邮箱哈希
        await _set_mail_hash(email, password_hash)

        logging.info("User registration successful: %s", _sanitize_for_log(email))

        response = JSONResponse({
            "success": True,
        }, status_code=201)
        response.set_cookie(
            key="api_token",
            value=api_token,
            httponly=True,
            secure=_is_request_secure(request)
        )
        return response

    except Exception as e:
        logging.error("Signup error: %s", e)
        return JSONResponse(
            {"success": False, "error": "Registration failed"},
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR
        )

@auth_router.post("/login/email")
async def email_login(request: Request, login_data: EmailLoginRequest) -> JSONResponse:
    """处理邮箱/密码用户登录。"""
    try:
        # 检查邮箱认证是否已启用
        if not _is_email_auth_enabled():
            return JSONResponse(
                {"success": False, "error": "Email authentication is not enabled"},
                status_code=status.HTTP_403_FORBIDDEN
            )

        # 验证必填字段
        if not login_data.email or not login_data.password:
            return JSONResponse(
                {"success": False, "error": "Email and password are required"},
                status_code=status.HTTP_400_BAD_REQUEST
            )

        email = login_data.email.strip().lower()
        password = login_data.password

        # 验证邮箱格式
        if not _validate_email(email):
            return JSONResponse(
                {"success": False, "error": "Invalid email format"},
                status_code=status.HTTP_400_BAD_REQUEST
            )

        # 认证用户
        success, result = await _authenticate_email_user(email, password)

        if not success:
            return JSONResponse(
                {"success": False, "error": result},
                status_code=status.HTTP_401_UNAUTHORIZED
            )

        # 设置会话数据 - 当 success 为 True 时，result 是字典
        if isinstance(result, dict):
            identity_props = result.get("identity") or {}

            user_data = {
                'id': identity_props.get("provider_user_id", email),
                'email': identity_props.get('email', email),
                'name': identity_props.get('name', ''),
                'picture': identity_props.get('picture', ''),
            }

            # 若存在已注册的 Google 回调处理器，则调用它以存储用户数据。
            handler = getattr(request.app.state, "callback_handler", None)
            if handler:
                api_token = secrets.token_urlsafe(32)  # 约 43 个字符，难以猜测

                # 调用已注册的处理器（若为异步则等待）
                persisted = await handler('email', user_data, api_token)
                if not persisted:
                    logging.error("Email login token persistence failed")
                    await delete_user_token(api_token)
                    return JSONResponse(
                        {"success": False, "error": "Authentication failed"},
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    )
                response = JSONResponse({"success": True}, status_code=200)
                
                response.set_cookie(
                    key="api_token",
                    value=api_token,
                    httponly=True,
                    secure=_is_request_secure(request)
                )
                return response
            
        return JSONResponse(
            {"success": False, "error": "Authentication failed"},
            status_code=status.HTTP_401_UNAUTHORIZED
        )
    except Exception as e:
        logging.error("Login error: %s", e)
        return JSONResponse(
            {"success": False, "error": "Login failed"},
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR
        )

# ---- 辅助函数 ----
def _get_provider_client(request: Request, provider: str):
    """从 app.state.oauth 中获取 OAuth provider 客户端。"""
    oauth = getattr(request.app.state, "oauth", None)
    if not oauth:
        raise HTTPException(status_code=500, detail="OAuth not configured")

    client = getattr(oauth, provider, None)
    if not client:
        raise HTTPException(status_code=500, detail=f"OAuth provider {provider} not configured")
    return client

def _build_callback_url(request: Request, path: str) -> str:
    """构造绝对回调 URL，若提供 OAUTH_BASE_URL 则以其为准。"""
    base_override = os.getenv("OAUTH_BASE_URL")
    base = base_override if base_override else str(request.base_url)
    if not base.endswith("/"):
        base += "/"
    return urljoin(base, path.lstrip("/"))

# ---- 路由 ----
@auth_router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def home() -> HTMLResponse:
    """
    提供 React 单页应用（SPA）。
    React 应用通过 /auth-status 端点处理认证状态。
    """
    from fastapi.responses import FileResponse
    
    # 提供 React 构建产物中的 index.html
    dist_path = Path(__file__).resolve().parents[1] / "../app/dist"
    index_path = dist_path / "index.html"
    
    if not index_path.exists():
        return HTMLResponse(
            content="""
            <html>
                <head><title>QueryWeaver - Build Required</title></head>
                <body style="font-family: system-ui; padding: 2rem; max-width: 800px; margin: 0 auto;">
                    <h1>🛠️ Frontend Not Built</h1>
                    <p>Please build the React frontend first:</p>
                    <pre style="background: #f5f5f5; padding: 1rem; border-radius: 4px;">cd app && npm run build</pre>
                    <p>Or run in development mode (recommended for development):</p>
                    <pre style="background: #f5f5f5; padding: 1rem; border-radius: 4px;">cd app && npm run dev</pre>
                    <p><small>The dev server will run on <a href="http://localhost:8080">http://localhost:8080</a> with hot reload.</small></p>
                </body>
            </html>
            """,
            status_code=503
        )
    
    return FileResponse(index_path)

@auth_router.get("/login/google", name="google.login", response_class=RedirectResponse)
async def login_google(request: Request) -> RedirectResponse:
    """发起 Google OAuth 登录流程。

    参数:
        request (Request): 传入的请求。

    返回:
        RedirectResponse: 指向 Google OAuth 端点的重定向响应。
    """

    # 检查 Google 认证是否已启用
    if not _is_google_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Google authentication is not configured"
        )

    google = _get_provider_client(request, "google")
    redirect_uri = _build_callback_url(request, "login/google/authorized")

    # 若 localhost 与 127.0.0.1 很可能不匹配，则给出有用提示
    if not os.getenv("OAUTH_BASE_URL") and "127.0.0.1" in str(request.base_url):
        logging.warning(
            "OAUTH_BASE_URL not set and base URL is 127.0.0.1; "
            "if your Google OAuth app uses 'http://localhost:5000', "
            "set OAUTH_BASE_URL=http://localhost:5000 to avoid redirect_uri mismatch."
        )

    return await google.authorize_redirect(request, redirect_uri)


@auth_router.get("/login/google/authorized", response_class=RedirectResponse)
async def google_authorized(request: Request) -> RedirectResponse:
    """
    处理 Google OAuth 回调与用户授权。

    参数:
        request (Request): 传入的请求。

    返回:
        RedirectResponse: 处理完回调后的重定向响应。
    """
    # 检查 Google 认证是否已启用
    if not _is_google_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Google authentication is not configured"
        )

    try:
        google = _get_provider_client(request, "google")
        token = await google.authorize_access_token(request)
        resp = await google.get("userinfo", token=token)
        if resp.status_code != 200:
            logging.warning("Failed to retrieve user info from Google")
            raise HTTPException(status_code=400, detail="Failed to get user info from Google")

        user_info = resp.json()

        if user_info:
            user_data = {
                'id': user_info.get('id') or user_info.get('sub'),
                'email': user_info.get('email'),
                'name': user_info.get('name'),
                'picture': user_info.get('picture'),
            }

            # 若存在已注册的 Google 回调处理器，则调用它以存储用户数据。
            handler = getattr(request.app.state, "callback_handler", None)
            if handler:
                api_token = secrets.token_urlsafe(32)  # 约 43 个字符，难以猜测

                # 调用已注册的处理器（若为异步则等待）
                persisted = await handler('google', user_data, api_token)
                if not persisted:
                    raise HTTPException(
                        status_code=500, detail="Authentication token could not be stored"
                    )

                redirect = RedirectResponse(url="/", status_code=302)
                redirect.set_cookie(
                    key="api_token",
                    value=api_token,
                    httponly=True,
                    secure=True
                )

                return redirect

            # 处理器未设置 - 记录日志并抛出错误，以防静默失败
            logging.error("Google OAuth callback handler not registered in app state")
            raise HTTPException(status_code=500, detail="Authentication handler not configured")

        # 若执行到此处，说明 user_info 为假值
        logging.warning("No user info received from Google OAuth")
        raise HTTPException(status_code=400, detail="Failed to get user info from Google")

    except Exception as e:
        logging.error("Google OAuth authentication failed: %s", str(e))  # nosemgrep
        raise HTTPException(status_code=400, detail="Authentication failed") from e


@auth_router.get("/login/google/callback", response_class=RedirectResponse)
async def google_callback_compat(request: Request) -> RedirectResponse:
    """为兼容性处理 Google OAuth 回调重定向。"""
    qs = f"?{request.url.query}" if request.url.query else ""
    redirect = f"/login/google/authorized{qs}"
    return RedirectResponse(url=redirect, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@auth_router.get("/login/github",  name="github.login", response_class=RedirectResponse)
async def login_github(request: Request) -> RedirectResponse:
    """处理 GitHub OAuth 登录重定向。"""
    # 检查 GitHub 认证是否已启用
    if not _is_github_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="GitHub authentication is not configured"
        )

    github = _get_provider_client(request, "github")
    redirect_uri = _build_callback_url(request, "login/github/authorized")

    # 若 localhost 与 127.0.0.1 很可能不匹配，则给出有用提示
    if not os.getenv("OAUTH_BASE_URL") and "127.0.0.1" in str(request.base_url):
        logging.warning(
            "OAUTH_BASE_URL not set and base URL is 127.0.0.1; "
            "if your GitHub OAuth app uses 'http://localhost:5000', "
            "set OAUTH_BASE_URL=http://localhost:5000 to avoid redirect_uri mismatch."
        )

    return await github.authorize_redirect(request, redirect_uri)


@auth_router.get("/login/github/authorized", response_class=RedirectResponse)
async def github_authorized(request: Request) -> RedirectResponse:
    """处理 GitHub OAuth 授权回调。"""
    # 检查 GitHub 认证是否已启用
    if not _is_github_auth_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="GitHub authentication is not configured"
        )
    try:
        github = _get_provider_client(request, "github")
        token = await github.authorize_access_token(request)

        # 获取 GitHub 用户信息
        resp = await github.get("user", token=token)
        if resp.status_code != 200:
            logging.error("Failed to fetch GitHub user info: %s", resp.text)  # nosemgrep
            return RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)

        user_info = resp.json()

        # 若邮箱不公开则获取用户邮箱
        email = user_info.get("email")
        if not email:
            # 尝试从 emails 端点获取主邮箱
            email_resp = await github.get("user/emails", token=token)
            if email_resp.status_code == 200:
                emails = email_resp.json()
                for email_obj in emails:
                    if email_obj.get("primary"):
                        email = email_obj.get("email")
                        break

        if user_info:
            user_data = {
                'id': user_info.get('id'),
                'email': email,
                'name': user_info.get('name'),
                'picture': user_info.get('avatar_url'),
            }

            # 若存在已注册的 GitHub 回调处理器，则调用它以存储用户数据。
            handler = getattr(request.app.state, "callback_handler", None)
            if handler:
                api_token = secrets.token_urlsafe(32)  # 约 43 个字符，难以猜测

                # 调用已注册的处理器（若为异步则等待）
                persisted = await handler('github', user_data, api_token)
                if not persisted:
                    raise HTTPException(
                        status_code=500, detail="Authentication token could not be stored"
                    )

                redirect = RedirectResponse(url="/", status_code=302)
                redirect.set_cookie(
                    key="api_token",
                    value=api_token,
                    httponly=True,
                    secure=True
                )

                return redirect

            # 处理器未设置 - 记录日志并抛出错误，以防静默失败
            logging.error("GitHub OAuth callback handler not registered in app state")
            raise HTTPException(status_code=500, detail="Authentication handler not configured")

        # 若执行到此处，说明 user_info 为假值
        logging.warning("No user info received from GitHub OAuth")
        raise HTTPException(status_code=400, detail="Failed to get user info from Github")

    except Exception as e:
        logging.error("GitHub OAuth authentication failed: %s", str(e))  # nosemgrep
        raise HTTPException(status_code=400, detail="Authentication failed") from e


@auth_router.get("/login/github/callback", response_class=RedirectResponse)
async def github_callback_compat(request: Request) -> RedirectResponse:
    """为兼容性处理 GitHub OAuth 回调重定向。"""
    qs = f"?{request.url.query}" if request.url.query else ""
    redirect = f"/login/github/authorized{qs}"
    return RedirectResponse(url=redirect, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@auth_router.get("/auth-status")
async def auth_status(request: Request) -> JSONResponse:
    """检查 React 应用的认证状态。

    返回:
        JSONResponse: 若已认证则返回带有用户信息的认证状态
    """
    user_info, is_authenticated = await validate_user(request)
    
    if is_authenticated and user_info:
        return JSONResponse(
            content={
                "authenticated": True,
                "user": {
                    "id": str(user_info.get("id")),
                    "email": user_info.get("email"),
                    "name": user_info.get("name"),
                    "picture": user_info.get("picture"),
                    "provider": user_info.get("provider")
                }
            }
        )
    
    # 未认证 - 返回 200 及 authenticated: false
    # 这不是错误 - 未认证用户仍可使用应用
    return JSONResponse(
        content={"authenticated": False},
        status_code=200
    )


@auth_router.get("/logout")
@auth_router.post("/logout")
async def logout(request: Request):
    """处理用户注销并删除会话 cookie。

    为兼容性同时支持 GET 和 POST 方法：
    - GET: 用于直接导航（书签、链接、旧客户端）
    - POST: 用于应用内的程序化注销
    """
    # 对于 GET 请求，重定向到首页
    if request.method == "GET":
        response = RedirectResponse(url="/", status_code=302)
        api_token = request.cookies.get("api_token")
        if api_token:
            response.delete_cookie("api_token")
            await delete_user_token(api_token)
        return response

    # 对于 POST 请求，返回 JSON
    response = JSONResponse(content={"success": True})
    api_token = request.cookies.get("api_token")
    if api_token:
        response.delete_cookie("api_token")
        await delete_user_token(api_token)
    return response

# ---- 供应用工厂使用 ----
def init_auth(app):
    """为应用初始化 OAuth 与会话。"""

    config = Config(environ=os.environ)
    oauth = OAuth(config)

    # 仅当凭据可用时才注册 Google OAuth
    if _is_google_auth_enabled():
        oauth.register(
            name="google",
            client_id=os.getenv("GOOGLE_CLIENT_ID"),
            client_secret=os.getenv("GOOGLE_CLIENT_SECRET"),
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            api_base_url="https://openidconnect.googleapis.com/v1/",
            client_kwargs={"scope": "openid email profile"},
        )
        logging.info("Google OAuth initialized successfully")
    else:
        logging.info("Google OAuth not configured - skipping registration")

    # 仅当凭据可用时才注册 GitHub OAuth
    if _is_github_auth_enabled():
        oauth.register(
            name="github",
            client_id=os.getenv("GITHUB_CLIENT_ID"),
            client_secret=os.getenv("GITHUB_CLIENT_SECRET"),
            access_token_url="https://github.com/login/oauth/access_token",
            authorize_url="https://github.com/login/oauth/authorize",
            api_base_url="https://api.github.com/",
            client_kwargs={"scope": "user:email"},
        )
        logging.info("GitHub OAuth initialized successfully")
    else:
        logging.info("GitHub OAuth not configured - skipping registration")

    app.state.oauth = oauth

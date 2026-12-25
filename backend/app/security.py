"""Small dependency-light HS256 JWT and PBKDF2 password helpers."""
import os, json, hmac, hashlib, secrets, base64, time
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from .database import get_db
from .models import User

SECRET_KEY = os.getenv("JWT_SECRET", "dev-only-change-this-secret-before-deploying").encode()
TOKEN_MINUTES = int(os.getenv("TOKEN_MINUTES", "10080"))
bearer = HTTPBearer(auto_error=False)

def b64(data: bytes) -> str: return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
def unb64(data: str) -> bytes: return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
def hash_password(password: str) -> str:
    salt=secrets.token_bytes(16); digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,310000)
    return f"pbkdf2_sha256${b64(salt)}${b64(digest)}"
def verify_password(password: str, hashed: str) -> bool:
    try:
        scheme,salt,digest=hashed.split("$")
        if scheme!="pbkdf2_sha256": return False
        actual=hashlib.pbkdf2_hmac("sha256",password.encode(),unb64(salt),310000)
        return hmac.compare_digest(actual,unb64(digest))
    except Exception: return False
def create_token(user: User) -> str:
    header=b64(json.dumps({"alg":"HS256","typ":"JWT"},separators=(",",":")).encode())
    payload=b64(json.dumps({"sub":str(user.id),"role":user.role,"exp":int(time.time())+TOKEN_MINUTES*60},separators=(",",":")).encode())
    signing=f"{header}.{payload}".encode(); signature=b64(hmac.new(SECRET_KEY,signing,hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"
def decode_token(token: str) -> dict:
    try:
        head,payload,sig=token.split("."); expected=b64(hmac.new(SECRET_KEY,f"{head}.{payload}".encode(),hashlib.sha256).digest())
        if not hmac.compare_digest(sig,expected): raise ValueError("signature")
        data=json.loads(unb64(payload))
        if int(data["exp"]) < int(time.time()): raise ValueError("expired")
        return data
    except Exception: raise HTTPException(401,"Invalid or expired token")

def current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if not credentials: raise HTTPException(401, "Bearer token required")
    payload=decode_token(credentials.credentials)
    try: uid=int(payload["sub"])
    except Exception: raise HTTPException(401,"Invalid token subject")
    user=db.get(User,uid)
    if not user: raise HTTPException(401,"User no longer exists")
    return user

def admin_only(user: User = Depends(current_user)) -> User:
    if user.role != "admin": raise HTTPException(403, "Admin role required")
    return user

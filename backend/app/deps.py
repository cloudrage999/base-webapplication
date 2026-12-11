"""Shared FastAPI dependencies (kept out of main.py so routers/ modules can import them without a cycle)."""
from fastapi import Depends, HTTPException, status

from auth import get_current_user


async def require_admin(current_user: dict = Depends(get_current_user)):
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin required")
    return current_user

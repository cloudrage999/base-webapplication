"""Request / response models shared by the auth and admin routers."""
from typing import Optional

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from security_utils import PasswordPolicyError, validate_password_strength, validate_username


class UserLogin(BaseModel):
    # bounded: an unbounded field is a free way to make the server parse and hash megabytes per request
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=128)
    captcha_token: Optional[str] = Field(None, max_length=8192)
    # Self-hosted fallback captcha (see security_utils.generate_simple_captcha) --
    # used when no hCaptcha secret key is configured. Both are sent together
    # by the frontend when the "simple" captcha mode is active.
    simple_captcha_id: Optional[str] = Field(None, max_length=64)
    simple_captcha_answer: Optional[str] = Field(None, max_length=32)
    remember_device: bool = False

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    username: str
    role: str
    must_change_password: bool = False
    device_token: Optional[str] = None
    mfa_enroll_required: bool = False      # the MFA policy covers this person: set up an authenticator app before anything else

class DeviceLoginRequest(BaseModel):
    device_token: str

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

class UserCreate(BaseModel):
    # BOUNDS (2026-09): email removed from the app entirely, per request --
    # it was already flagged (see config.js's escapeHtml comment) as
    # unvalidated free text with no format check and no length bound,
    # rendered into the admin Users table. Rather than keep patching a
    # field nobody wants, it's gone: not accepted here, not stored, not
    # shown. The `email` column stays in the database schema/model
    # (dropping a live column needs a real migration this project
    # deliberately doesn't have -- see schema.sql's own header comment --
    # so it's left as a harmless, permanently-unused column rather than
    # risking a migration step against a database this code doesn't
    # control the deployment of).
    username: str
    password: str
    role: str = "user"

    @field_validator('username')
    @classmethod
    def username_valid(cls, v):
        try:
            validate_username(v)
        except PasswordPolicyError as e:
            raise ValueError(str(e))
        return v

    @field_validator('password')
    @classmethod
    def password_valid(cls, v, info: ValidationInfo):
        # Shared policy (security_utils.validate_password_strength) so this
        # can never drift from the rules enforced on admin-reset and
        # self-service change -- one function, one set of rules.
        try:
            validate_password_strength(v, username=info.data.get('username'))
        except PasswordPolicyError as e:
            raise ValueError(str(e))
        return v

    @field_validator('role')
    @classmethod
    def role_valid(cls, v):
        if v not in ['user', 'admin']:
            raise ValueError('Role must be user or admin')
        return v

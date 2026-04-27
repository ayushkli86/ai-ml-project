"""DocuMind API: auth (JWT + refresh rotation + OAuth2 client credentials + scopes), PDF ingestion,
and cited, streaming question answering."""
import asyncio
import hashlib
import hmac
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import (BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response,
                     UploadFile, WebSocket, status)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from documind import __version__, jobs, obs, rag, webhooks
from documind.config import get_settings
from documind.db import ApiClient, Document, User, get_db, get_sessionmaker
from documind.kv import get_kv, make_redis

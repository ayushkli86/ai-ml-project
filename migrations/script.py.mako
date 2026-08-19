"""${message}"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
${imports if imports else ''}

revision: str = ${repr(up_revision)}
down_revision: Union[str, None] = ${repr(down_revision)}

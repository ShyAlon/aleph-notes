from pydantic import BaseModel, Field
class StartRequest(BaseModel):
    title: str = Field(default="Untitled meeting", min_length=1, max_length=200)

from typing import Annotated
from pydantic import StringConstraints
class RenameRequest(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

class SpeakerRenameRequest(BaseModel):
    speaker: Annotated[str, StringConstraints(min_length=1,max_length=200)]
    name: Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=120,pattern=r'^[^\x00-\x1f\x7f]+$')]

class ReorderRequest(BaseModel):
    ids: list[str] = Field(max_length=10000)

class OnlySpeakerRequest(BaseModel):
    speaker: Annotated[str, StringConstraints(min_length=1,max_length=200)] | None = None

class NotesRequest(BaseModel):
    notes: str = Field(max_length=20000)

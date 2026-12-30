from datetime import date
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

class Scope(Input):
    department: str = Field(min_length=1, max_length=80)
    scope: str = Field(min_length=1, max_length=8000)
    start_date: date
    due_date: date
    priority: Literal['low','medium','high','critical'] = 'medium'
    @model_validator(mode='after')
    def dates(self):
        if self.due_date < self.start_date:
            raise ValueError('Deadline must be on or after start date')
        return self

class NewProject(Scope):
    name: str = Field(min_length=1, max_length=255)

class ClientLink(Scope):
    existing_project_id: int = Field(gt=0)

class Edit(Scope):
    version: int = Field(gt=0)

class Progress(Input):
    progress: Decimal = Field(ge=0, le=100, max_digits=5, decimal_places=2)
    version: int = Field(gt=0)
    reason: str = Field(default='', max_length=4000)

class Transition(Input):
    action: Literal['complete','reopen','hold','resume','cancel']
    version: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=8000)

class Member(Input):
    employee_id: int = Field(gt=0)
    responsibility: str = Field(min_length=1, max_length=4000)
    start_date: date
    end_date: date
    allocation: Decimal = Field(gt=0, le=100, max_digits=5, decimal_places=2)
    @model_validator(mode='after')
    def dates(self):
        if self.end_date < self.start_date:
            raise ValueError('Invalid allocation dates')
        return self

class Daily(Input):
    work_date: date
    work_completed: str = Field(min_length=1, max_length=8000)
    blockers: str = Field(default='', max_length=8000)
    next_plan: str = Field(default='', max_length=8000)
    reason: str = Field(default='', max_length=4000)
    previous_revision: int = Field(default=0, ge=0)

class Hours(Input):
    employee_id: int = Field(gt=0)
    work_date: date
    minutes: int = Field(ge=0, le=1440)
    description: str = Field(min_length=1, max_length=4000)
    reason: str = Field(default='', max_length=4000)
    previous_revision: int = Field(default=0, ge=0)

class Release(Input):
    end_date: date
    reason: str = Field(min_length=1, max_length=4000)

class TaskCreate(Input):
    title: str = Field(min_length=1, max_length=255)
    employee_id: int = Field(gt=0)
    due_date: date

class TaskEdit(TaskCreate):
    status: Literal['pending','in_progress','rework','completed','cancelled']
    version: int = Field(gt=0)
    reason: str = Field(default='', max_length=4000)

class TaskRework(Input):
    version: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=4000)
    employee_id: int | None = Field(default=None, gt=0)

class OwnTaskStatus(Input):
    status: Literal['pending','in_progress','completed']
    version: int = Field(gt=0)
    reason: str = Field(default='', max_length=4000)

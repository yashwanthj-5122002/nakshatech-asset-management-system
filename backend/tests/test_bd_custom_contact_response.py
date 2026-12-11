from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.database import Base
from app.modules.bd_employee.custom_response_migration import ensure_bd_custom_response_schema
from app.modules.bd_employee.models import BdEmployeeContactActivity, BdEmployeeProspect
from app.modules.bd_employee.router import ActivityInput, ProspectUpdate, contact_history, log_contact, update_prospect


def test_custom_response_lifecycle():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[BdEmployeeProspect.__table__, BdEmployeeContactActivity.__table__])
    with Session(engine) as db:
        lead = BdEmployeeProspect(owner_user_id=1, company_name="Example company")
        db.add(lead)
        db.commit()
        pid = lead.id
        with pytest.raises(HTTPException) as missing:
            log_contact(pid, ActivityInput(channel="phone", outcome="other", custom_response=" "), db=db, owner_id=1)
        assert missing.value.status_code == 422
        db.rollback()
        with pytest.raises(HTTPException) as unauthorized:
            log_contact(pid, ActivityInput(channel="phone", outcome="other", custom_response="Private"), db=db, owner_id=2)
        assert unauthorized.value.status_code == 404
        db.rollback()
        result = log_contact(pid, ActivityInput(channel="email", outcome="other", custom_response="  Waiting for approval  ", next_followup_date=date(2027, 1, 1)), db=db, owner_id=1)
        assert result["status"] == "other"
        assert result["custom_response"] == "Waiting for approval"
        assert lead.next_followup_date == date(2027, 1, 1)
        assert update_prospect(pid, ProspectUpdate(status="other"), db=db, owner_id=1)["custom_response"] == "Waiting for approval"
        log_contact(pid, ActivityInput(channel="email", outcome="interested"), db=db, owner_id=1)
        assert lead.status == "interested"
        assert lead.custom_response is None
        events = contact_history(pid, db=db, owner_id=1)["items"]
        assert events[0]["outcome"] == "interested"
        assert events[1]["custom_response"] == "Waiting for approval"


def test_custom_response_schema_is_additive_and_repeatable():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE bd_employee_prospects (id INTEGER PRIMARY KEY, status VARCHAR(30))")
        conn.exec_driver_sql("CREATE TABLE bd_employee_contact_activities (id INTEGER PRIMARY KEY, outcome VARCHAR(30))")
        conn.exec_driver_sql("INSERT INTO bd_employee_prospects VALUES (1, 'interested')")
        conn.exec_driver_sql("INSERT INTO bd_employee_contact_activities VALUES (1, 'interested')")
    ensure_bd_custom_response_schema(engine)
    ensure_bd_custom_response_schema(engine)
    with engine.connect() as conn:
        assert tuple(conn.exec_driver_sql("SELECT status, custom_response FROM bd_employee_prospects").one()) == ("interested", None)
        assert tuple(conn.exec_driver_sql("SELECT outcome, custom_response FROM bd_employee_contact_activities").one()) == ("interested", None)

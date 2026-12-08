from sqlalchemy import select,text
from collections import Counter
from datetime import timedelta
from app.core.database import SessionLocal
from app.models.entities import User
from app.api.dependencies import CurrentAuth
from app.modules.team_projects.analytics import today
from app.modules.team_projects.permissions import access_for
from app.modules.team_projects.router import listing
from app.modules.operations.pilot_router import list_pilots
from app.core.management_access import MANAGEMENT_ACCOUNTS

with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    u=db.scalar(select(User).where(User.email==MANAGEMENT_ACCOUNTS[0].email))
    auth=CurrentAuth(u,{'role':u.role},None)
    a=access_for(db,auth)
    now=today()
    rows=listing(start=now.replace(day=1),end=now,db=db,a=a)
    print('team-list', len(rows),'modes',dict(Counter(r['automatic']['mode'] for r in rows)),'available-progress',sum(r['progress'] is not None for r in rows),'status',dict(Counter(r['status'] for r in rows)))
    if db.scalar(text("select to_regclass('public.ops_pilot_projects')")):
        print('pilot-list',len(list_pilots(db=db,auth=auth)))
    else:
        print('pilot-list missing table')

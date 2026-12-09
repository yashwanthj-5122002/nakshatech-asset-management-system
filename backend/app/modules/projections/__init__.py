"""Projections module (business pipeline + confirmed-project forecasting).

Additive module: it never copies, replaces or deletes the existing project,
employee, client, invoice or payment records. It stores only projection and
revision data and reads operational/financial facts from the existing modules.
"""

from app.modules.projections import models as models  # noqa: F401

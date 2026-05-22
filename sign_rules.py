# src/rules/sign_rules.py

"""
Vorzeichen-Normalisierungsregeln.

KRITISCH: Diese Regeln sind die Grundlage aller Berechnungen.
Fehler hier führen zu falschen Ergebnissen in allen nachgelagerten
Schritten. Änderungen müssen durch zwei Personen reviewed werden.

ANNAHMEN:
[A001] G/L Account Typ ist in der Konfiguration oder Stammdaten definiert
[A002] SAP Export enthält Erlöse als NEGATIVE Zahlen, Kosten als POSITIVE
[A003] SAC Export enthält Erlöse als POSITIVE Zahlen, Kosten als NEGATIVE
[A005] Sonderkonten (z.B. WIP, Bestandsveränderungen) müssen explizit
       konfiguriert sein - werden sonst als UNCLASSIFIED behandelt
"""

from typing import Optional
import logging
import pandas as pd
from src.models.canonical import AccountType, TransformationStep

logger = logging.getLogger(__name__)


# Account Type Mapping
# ANNAHME [A001]: Diese Zuordnung muss manuell gepflegt werden
# In der Praxis: aus SAP Account-Stammdaten befüllen
ACCOUNT_TYPE_CONFIG = {
    # G/L Account Ranges → Account Type
    # Format: (from_account, to_account, account_type)
    "ranges": [
        ("8000000", "8999999", AccountType.REVENUE),  # Revenue Accounts [ASSUMPTION A006]
        ("9000000", "9999999", AccountType.COST),     # COGS/Cost Accounts [ASSUMPTION A007]
    ],
    # Explizite Account-Zuordnungen (überschreiben Ranges)
    "explicit": {
        "8000001": AccountType.REVENUE,
        "9000001": AccountType.COST,
    },
    # Account Nodes → Type (für Node-basiertes Matching)
    "nodes": {
        "TOTAL_SALES": AccountType.REVENUE,
        "GROSS_SALES": AccountType.REVENUE,
        "NET_SALES": AccountType.REVENUE,
        "DISCOUNTS": AccountType.COST,
        "COGS": AccountType.COST,
        "GROSS_PROFIT": AccountType.REVENUE,  # Net-Konto, aber positiv = gut
        "SGA": AccountType.COST,
        "EBIT": AccountType.REVENUE,
    }
}


def determine_account_type(gl_account: str, account_node: str = "") -> AccountType:
    """
    Bestimmt den Account-Typ für ein G/L-Konto.
    
    Reihenfolge:
    1. Explizite Zuordnung
    2. Account Node
    3. Range-basiert
    4. UNCLASSIFIED (→ warnt und erzwingt Human Review)
    
    Args:
        gl_account: G/L Kontonummer
        account_node: Account-Knoten (z.B. "NET_SALES")
    
    Returns:
        AccountType
    
    ANNAHME [A001]: Konfiguration ist vollständig und aktuell
    """
    # 1. Explizite Zuordnung
    if gl_account in ACCOUNT_TYPE_CONFIG["explicit"]:
        return ACCOUNT_TYPE_CONFIG["explicit"][gl_account]
    
    # 2. Account Node (falls vorhanden)
    if account_node and account_node.upper() in ACCOUNT_TYPE_CONFIG["nodes"]:
        return ACCOUNT_TYPE_CONFIG["nodes"][account_node.upper()]
    
    # 3. Range-basiert
    for from_acc, to_acc, acc_type in ACCOUNT_TYPE_CONFIG["ranges"]:
        if from_acc <= gl_account <= to_acc:
            return acc_type
    
    # 4. Unbekannt → warnt!
    logger.warning(
        f"ANNAHME VERLETZT: Account Type für G/L {gl_account} (Node: {account_node}) "
        f"konnte nicht bestimmt werden. Behandle als OTHER. "
        f"→ HUMAN REVIEW ERFORDERLICH"
    )
    return AccountType.OTHER


def normalize_sap_sign(
    amount: Optional[float],
    account_type: AccountType,
    gl_account: str,
    record_id: str
) -> tuple[Optional[float], TransformationStep]:
    """
    Normalisiert SAP-Vorzeichen zum Canonical Standard.
    
    SAP Konvention:
      Erlöse: NEGATIV → Canonical: POSITIV (× -1)
      Kosten: POSITIV → Canonical: NEGATIV (× -1)
    
    ACHTUNG: Beide werden mit -1 multipliziert!
    
    ANNAHME [A002]: SAP-Export folgt dieser Konvention konsistent.
    
    Returns:
        (normalized_amount, transformation_step)
    
    Raises:
        ValueError: Wenn account_type == OTHER (verhindert stille Fehler)
    """
    if amount is None:
        step = TransformationStep(
            agent="HarmonizationAgent",
            rule_id="SIGN-SAP-NULL",
            description=f"SAP amount ist NULL für GL {gl_account} – keine Konvertierung",
            before_value=None,
            after_value=None,
            assumption_ids=["A002"]
        )
        return None, step

    if account_type == AccountType.OTHER:
        raise ValueError(
            f"[RC-99 Risiko] Account Type für G/L {gl_account} ist OTHER. "
            f"Vorzeichen-Normalisierung nicht möglich. "
            f"Human Review erforderlich. Record ID: {record_id}"
        )

    # SAP: Erlöse negativ, Kosten positiv → beide ×(-1) → canonical positiv/negativ
    normalized = amount * (-1)

    step = TransformationStep(
        agent="HarmonizationAgent",
        rule_id="SIGN-SAP-001",
        description=(
            f"SAP Sign Normalization: G/L {gl_account} ({account_type.value}). "
            f"Regel: SAP_amount × (-1). "
            f"Erlös {amount:.2f} → {normalized:.2f} (canonical: positiv). "
            f"ANNAHME [A002]: SAP Erlöse sind negativ, Kosten positiv."
        ),
        before_value=amount,
        after_value=normalized,
        assumption_ids=["A001", "A002"]
    )

    return normalized, step


def normalize_sac_sign(
    amount: Optional[float],
    account_type: AccountType,
    gl_account: str,
    record_id: str
) -> tuple[Optional[float], TransformationStep]:
    """
    Validiert SAC-Vorzeichen gegen Canonical Standard.
    
    SAC Konvention (ANNAHME [A003]):
      Erlöse: POSITIV → Canonical: POSITIV (kein Faktor, aber Validierung!)
      Kosten: NEGATIV → Canonical: NEGATIV (kein Faktor, aber Validierung!)
    
    WICHTIG: Auch wenn kein Vorzeichen-Flip nötig, wird VALIDIERT
    ob die Daten der erwarteten Konvention entsprechen!
    
    Returns:
        (normalized_amount, transformation_step)
    """
    if amount is None:
        step = TransformationStep(
            agent="HarmonizationAgent",
            rule_id="SIGN-SAC-NULL",
            description=f"SAC amount ist NULL für GL {gl_account} – keine Konvertierung",
            before_value=None,
            after_value=None,
            assumption_ids=["A003"]
        )
        return None, step

    if account_type == AccountType.OTHER:
        raise ValueError(
            f"[RC-99 Risiko] Account Type für G/L {gl_account} (SAC) ist OTHER. "
            f"Record ID: {record_id}"
        )

    # Validierung: SAC sollte Erlöse POSITIV haben
    validation_ok = True
    validation_warning = ""

    if account_type == AccountType.REVENUE and amount < 0:
        validation_ok = False
        validation_warning = (
            f"WARNUNG: SAC Erlöskonto {gl_account} hat NEGATIVEN Wert {amount:.2f}. "
            f"Verletzt ANNAHME [A003]! Möglicher Sign-Fehler in SAC-Export. "
            f"Root Cause RC-01 Kandidat."
        )
        logger.warning(validation_warning)

    elif account_type == AccountType.COST and amount > 0:
        validation_ok = False
        validation_warning = (
            f"WARNUNG: SAC Kostenkonto {gl_account} hat POSITIVEN Wert {amount:.2f}. "
            f"Verletzt ANNAHME [A003]! Möglicher Sign-Fehler in SAC-Export. "
            f"Root Cause RC-01 Kandidat."
        )
        logger.warning(validation_warning)

    # SAC braucht keine Konvertierung (wenn Konvention eingehalten)
    normalized = amount

    rule_id = "SIGN-SAC-001" if validation_ok else "SIGN-SAC-001-WARN"
    step = TransformationStep(
        agent="HarmonizationAgent",
        rule_id=rule_id,
        description=(
            f"SAC Sign Validation: G/L {gl_account} ({account_type.value}). "
            f"Kein Vorzeichen-Flip (SAC Erlöse bereits positiv). "
            f"Validierung: {'OK' if validation_ok else 'FEHLGESCHLAGEN - ' + validation_warning} "
            f"ANNAHME [A003]."
        ),
        before_value=amount,
        after_value=normalized,
        assumption_ids=["A001", "A003"]
    )

    return normalized, step

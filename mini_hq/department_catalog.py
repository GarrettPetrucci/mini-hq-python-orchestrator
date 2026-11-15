"""Versioned presentation metadata. Never grants execution or schedule permission."""
from dataclasses import dataclass
import json
from pathlib import Path
from types import MappingProxyType
from threading import RLock

SCHEMA = 'den-fantasy.departments.v1'
ROOT = Path(__file__).resolve().parents[1]
DEPARTMENTS = MappingProxyType({
    '1000': 'Website & Publishing', '2000': 'Data Operations',
    '3000': 'Visuals & Reports', '10000': 'Inactive Operations',
})
PENDING_ID = 'catalog:3002'
PENDING_ALIASES = frozenset((PENDING_ID, '3002', 'generate_weekly_fantasy_charts'))
_CATALOG = None
_CATALOG_LOCK = RLock()
# Explicit compatibility contract; semantic aliases must never be inferred.
CONTRACT = (
    (13, '1001', 'build_legacy_website', 'build_static_website', 130),
    (14, '1002', 'sync_den_website', 'update_den_website', 140),
    (1, '2001', 'refresh_weekly_data', 'refresh_completed_weekly_data', 10),
    (2, '2002', 'refresh_player_profiles', 'refresh_player_profiles', 20),
    (11, '2003', 'refresh_rankings_sources', 'refresh_consensus_rankings', 110),
    (3, '2004', 'refresh_injury_data', 'refresh_injury_data', 30),
    (4, '2005', 'prepare_injury_stories', 'prepare_injury_stories', 40),
    (None, '2006', 'refresh_player_usage', 'refresh_player_usage', 45),
    (None, '2007', 'refresh_defense_vs_position', 'refresh_defense_vs_position', 46),
    (12, '3001', 'build_consensus_rankings', 'build_consensus_rankings', 120),
    (5, '3003', 'render_afc_west_injuries', 'render_afc_west_injuries', 50),
    (6, '3004', 'render_all_team_injuries', 'render_all_team_injuries', 60),
    (7, '10001', 'build_best_team', 'build_best_ppr_weekly_team', 70),
    (8, '10002', 'render_best_team', 'render_best_ppr_weekly_team', 80),
    (9, '10003', 'calculate_target_share', 'calculate_team_target_share', 90),
    (10, '10004', 'render_target_share', 'render_team_target_share', 100),
)


@dataclass(frozen=True)
class Entry:
    number: str
    department: str
    operation_id: str | None
    launcher_key: str
    legacy_option: int | None
    execution_priority: int
    label: str
    pending: bool = False
    inactive: bool = False

    @property
    def view_id(self):
        return PENDING_ID if self.pending else self.operation_id


def validate_catalog(document, operations):
    if document.get('schema') != SCHEMA:
        raise ValueError('Unsupported department catalog schema')
    entries = tuple(Entry(**item) for item in document['operations'])
    numbers = [e.number for e in entries]
    if len(entries) != 17 or len(set(numbers)) != 17:
        raise ValueError('Catalog requires 16 mapped operations and one pending entry')
    actual = {(e.legacy_option, e.number, e.operation_id, e.launcher_key, e.execution_priority)
              for e in entries if not e.pending}
    if actual != set(CONTRACT):
        raise ValueError('Catalog differs from the approved explicit translation contract')
    registry = {op['id']: op for op in operations}
    if set(registry) != {row[2] for row in CONTRACT}:
        raise ValueError('Execution registry identity does not match catalog')
    pending = [e for e in entries if e.pending]
    if (len(pending) != 1 or pending[0].number != '3002' or
            pending[0].operation_id is not None or pending[0].legacy_option is not None or
            pending[0].launcher_key != 'generate_weekly_fantasy_charts' or
            pending[0].execution_priority != 125):
        raise ValueError('Charts must remain catalog-only and pending')
    for entry in entries:
        expected = '10000' if int(entry.number) >= 10000 else str(int(entry.number) // 1000 * 1000)
        if entry.department not in DEPARTMENTS or entry.department != expected:
            raise ValueError('Invalid or reserved presentation department')
        if type(entry.pending) is not bool or type(entry.inactive) is not bool or entry.inactive != (entry.department == '10000'):
            raise ValueError('Invalid pending/inactive metadata')
        if not entry.label.strip():
            raise ValueError('Catalog label is required')
        if not entry.pending and registry[entry.operation_id]['option'] != (int(entry.number) if entry.legacy_option is None else entry.legacy_option):
            raise ValueError('Legacy option identity mismatch')
    return entries


def catalog():
    # Keep an ordinary source-identifiable callable for owner.loaded_code().
    # A decorator wrapper would fail that existing safety check.
    global _CATALOG
    with _CATALOG_LOCK:
        if _CATALOG is None:
            document = json.loads((ROOT / 'config/department_catalog.json').read_text(encoding='utf-8'))
            operations = json.loads((ROOT / 'config/operations.json').read_text(encoding='utf-8'))
            _CATALOG = validate_catalog(document, operations)
        return _CATALOG


def entry_for(operation):
    identifier = operation.get('id') if isinstance(operation, dict) else operation
    return next((e for e in catalog() if e.operation_id == identifier and identifier is not None), None)


def display_number(operation):
    entry = entry_for(operation)
    return entry.number if entry else '3002' if (operation.get('id') if isinstance(operation,dict) else operation)==PENDING_ID else '\u2014'


def reject_pending(identifier):
    if str(identifier) in PENDING_ALIASES:
        raise PermissionError('3002 Weekly Fantasy Charts is pending; no execution, inspection, demo or schedule is available')


def board_operations(operations):
    """Fresh presentation copies, including one sentinel; never pass to Controller."""
    registry = {op['id']: op for op in operations}
    result = []
    for entry in sorted(catalog(), key=lambda e: int(e.number)):
        if entry.pending:
            op = dict(id=PENDING_ID, name=entry.label, employee='Unassigned')
        else:
            op = dict(registry[entry.operation_id])
            op['name'] = entry.label
        result.append(dict(op, display_number=entry.number,
                           presentation_department=entry.department,
                           pending=entry.pending, inactive=entry.inactive))
    return result


def manual_visual_operation(operations, identifier):
    """Manual launch metadata only; never registers or enables an automatic job."""
    registry={op['id']:op for op in operations}
    entry=next((e for e in catalog() if e.view_id==identifier and e.department=='3000'),None)
    if entry is None:raise ValueError('Unknown visual operation')
    if not entry.pending:return registry[identifier]
    return dict(registry['refresh_weekly_data'],id=PENDING_ID,option=None,
                name=entry.label,short_name='Weekly Fantasy Charts',production_enabled=False)

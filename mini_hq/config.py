import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_config(root=ROOT):
    root = Path(root).resolve()
    app = json.loads((root / 'config/app.json').read_text(encoding='utf-8'))
    workflows = json.loads((root / 'config/workflows.json').read_text(encoding='utf-8'))
    if len({w['id'] for w in workflows}) != len(workflows):
        raise ValueError('Duplicate workflow identifiers')
    for workflow in workflows:
        if workflow['production_enabled']:
            raise ValueError('Production execution is locked in code and configuration')
    by_id = {w['id']: w for w in workflows}
    def visit(identifier, trail):
        if identifier in trail:
            raise ValueError('Workflow dependency cycle: ' + ' -> '.join((*trail,identifier)))
        if identifier not in by_id:
            raise ValueError('Unregistered dependency: ' + identifier)
        for dependency in by_id[identifier]['dependencies']:
            visit(dependency['workflow'], (*trail,identifier))
    for identifier in by_id:
        visit(identifier, ())
    return app, workflows


def load_operations(root=ROOT):
    operations = json.loads((Path(root)/'config/operations.json').read_text(encoding='utf-8'))
    by_id = {op['id']:op for op in operations}
    if len(by_id) != len(operations) or sorted(op['option'] for op in operations) != [*range(1,15),2006,2007]:
        raise ValueError('Register 14 legacy operations plus native options 2006 and 2007')
    def visit(identifier, trail):
        if identifier in trail:
            raise ValueError('Operation dependency cycle')
        for dependency in by_id[identifier]['dependencies']:
            if dependency.get('operation'):
                if dependency['operation'] not in by_id:
                    raise ValueError('Unregistered operation dependency')
                visit(dependency['operation'], (*trail,identifier))
    for op in operations:
        if (op['production_enabled'] and op['id'] not in ('refresh_weekly_data','refresh_player_profiles','refresh_rankings_sources','refresh_injury_data','prepare_injury_stories','refresh_player_usage','refresh_defense_vs_position')) or op['schedule'].get('mode') == 'real':
            raise ValueError('Only guarded data operations have adapters; independent production authorization is required')
        visit(op['id'],())
    return operations


def operation_period(operation, parameters):
    from .periods import resolve
    period = validate_period(parameters)
    semantics = operation['period_semantics']
    resolved = resolve(operation, period)
    event_week = resolved['completed_game_week']
    execution_week = resolved['execution_week']
    return dict(period,report_week=period['week'],event_week=event_week,execution_week=execution_week,
                week_one_legacy_fallback=semantics=='completed_legacy' and event_week is None,
                applicability='No completed regular-season game week' if semantics=='completed' and event_week is None else 'Subject to saved-source availability')


def save_app(app, root=ROOT):
    path = Path(root) / 'config/app.json'
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(app, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def validate_period(parameters):
    season, week = int(parameters['season']), int(parameters['week'])
    if not 2000 <= season <= 2100 or not 1 <= week <= 18:
        raise ValueError('Season must be 2000–2100; week must be 1–18')
    return dict(parameters, season=season, week=week)

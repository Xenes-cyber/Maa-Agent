"""Build native task overlays for theme entry and resuming an exploration."""
from pathlib import Path

from ..config import write_json
from ..errors import UpstreamFormat
from ..operations.resources import task_definitions


def resume_routes(resource, theme):
    """Read the installed native Begin order, including explicit theme inheritance."""
    return _begin_routes(task_definitions(resource), theme)


def _begin_routes(definitions, theme):
    def routes(name, visited):
        if name in visited:
            raise UpstreamFormat('upstream_format: cyclic native Begin inheritance')
        entry = definitions.get(name, {})
        if 'next' in entry:
            order = entry['next']
            if not isinstance(order, list) or any(not isinstance(node, str) for node in order):
                raise UpstreamFormat('upstream_format: installed Begin.next requires task expressions')
            return order
        visited = {*visited, name}
        if entry.get('baseTask'):
            return routes(entry['baseTask'], visited)
        if '@' in name:
            prefix, base = name.split('@', 1)
            return [prefix + ('' if node.startswith('#') else '@') + node for node in routes(base, visited)]
        raise UpstreamFormat('upstream_format: installed resources require Roguelike@Begin.next for safe resume')

    return routes(theme + '@Roguelike@Begin', set())


_SETUP_ROUTES = {
    'squad': ('Roguelike@Squad-EnterPoint',),
    'roles': ('Roguelike@RolesDefault',),
    'recruit': ('Roguelike@RecruitMain', 'StartExplore@Roguelike@RecruitOther',
                'Roguelike@EnterAfterRecruit'),
}


def _setup_routes(definitions, theme, step):
    # The full StartExplore#next also includes difficulty and a fresh entry click.
    # Only use installed recognition nodes, never the unconditional recruitment fallback.
    names = _SETUP_ROUTES[step] if step else sum(_SETUP_ROUTES.values(), ())
    routes = []
    for name in names:
        themed = theme + '@' + name
        base, override = definitions.get(name, {}), definitions.get(themed, {})
        if not isinstance(base, dict) or not isinstance(override, dict):
            continue
        # A foreign alias can replace a recognizer with a JustReturn click. Only
        # allow the native unprefixed task and its matching theme specialization.
        if base.get('baseTask') or override.get('baseTask', name) != name:
            continue
        node = {**base, **override}
        algorithm = node.get('algorithm', 'MatchTemplate')
        if algorithm == 'OcrDetect' and node.get('text'):
            routes.append(themed)
        elif algorithm == 'MatchTemplate':
            # A themed {} uses its own filename even if the abstract base uses empty.png.
            template = override.get('template', themed + '.png') if themed in definitions else node.get('template')
            templates = template if isinstance(template, list) else [template]
            if not templates or any(not isinstance(t, str) or not t or t == 'empty.png' for t in templates):
                continue
            routes.append(themed)
    if step and not routes:
        raise UpstreamFormat('upstream_format: no recognized setup route for this theme')
    return routes


def monthly_overlay(settings, folder):
    """Backport MaaAssistantArknights #19567 only for the unmodified 6.23.3 task."""
    name = 'JieGarden@Roguelike@MonthlySquadRewardCompleted'
    node = task_definitions(settings.resource_root()).get(name, {})
    if node != {'specificRect': [490, 530, 45, 55], 'template': 'Roguelike@RewardCompleted.png'}:
        return None
    overlay = Path(folder) / 'monthly-resources'
    write_json(overlay / 'resource/tasks.json', {name: {'specificRect': [500, 536, 25, 45]}})
    return overlay


def resume_overlay(settings, folder, theme, *, setup=None, from_hall=False):
    """Preserve theme routing while blocking abandonment and fresh starts."""
    prefix = theme + '@'
    definitions = task_definitions(settings.resource_root())
    excluded_names = (
        'ExitThenAbandon', 'ExitThenAbandon_ToHardest', 'Abandon', 'AbandonConfirm',
        'StartExplore', 'StartExploreCD', 'StartExplore-EnterCheck', 'ChooseDifficulty')
    excluded = {scope + 'Roguelike@' + name for scope in ('', prefix) for name in excluded_names}
    order = [prefix + 'Roguelike@' + name for name in ('GamePass', 'MissionFailedFlag2', 'Continue')]
    order += [node for node in _begin_routes(definitions, theme) if node not in excluded and node not in order]
    routes = _setup_routes(definitions, theme, setup) if setup or from_hall else []
    tasks = {prefix + 'Roguelike@Begin': {'algorithm': 'JustReturn', 'next': routes if setup else order}}
    continuing = [node for node in order if node != prefix + 'Roguelike@Continue']
    tasks[prefix + 'Roguelike@Continue'] = {'next': continuing[:2] + routes + continuing[2:]}
    for name in ('Roguelike@ExitThenAbandon', 'Roguelike@ExitThenAbandon_ToHardest', 'Roguelike@Abandon',
                 'Roguelike@AbandonConfirm', 'Roguelike@StartExplore', 'Roguelike@StartExplore-EnterCheck',
                 'Roguelike@ChooseDifficulty'):
        tasks[prefix + name] = {'action': 'DoNothing',
                                'next': [prefix + 'RoguelikeControlTaskPlugin-Stop']}
        tasks[name] = {'action': 'DoNothing', 'next': ['RoguelikeControlTaskPlugin-Stop']}
    overlay = Path(folder) / 'resume-resources'
    write_json(overlay / 'resource/tasks.json', tasks)
    return overlay


def entry_overlay(settings, folder, theme):
    """Navigate to a theme while retaining starts, continuations and abandon controls."""
    prefix = theme + '@'
    stop = [prefix + 'RoguelikeControlTaskPlugin-Stop']
    tasks = {prefix + 'Roguelike@Begin': {'algorithm': 'JustReturn', 'next': [
        prefix + 'Roguelike@Continue', prefix + 'Roguelike@StartExplore',
        prefix + 'Roguelike@ReturnButtons#next', prefix + 'Roguelike@ReturnConfirm',
        prefix + 'Roguelike@StartUpThemes#next']}}
    for name in ('Continue', 'StartExplore', 'ChooseDifficulty', 'ExitThenAbandon', 'ExitThenAbandon_ToHardest', 'Abandon'):
        for scope in ('', prefix):
            tasks[scope + 'Roguelike@' + name] = {'action': 'DoNothing', 'next': stop}
    overlay = Path(folder) / 'entry-resources'
    write_json(overlay / 'resource/tasks.json', tasks)
    return overlay

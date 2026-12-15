"""Build native task overlays for theme entry and resuming an exploration."""
from pathlib import Path

from ..config import write_json
from ..errors import UpstreamFormat
from ..operations.resources import task_definitions


def resume_routes(resource, theme):
    """Read the installed native Begin order, including explicit theme inheritance."""
    definitions = task_definitions(resource)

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


def resume_overlay(settings, folder, theme):
    """Preserve theme routing while blocking abandonment and fresh starts."""
    prefix = theme + '@'
    excluded_names = (
        'ExitThenAbandon', 'Abandon', 'StartExplore', 'StartExploreCD', 'ChooseDifficulty')
    excluded = {scope + 'Roguelike@' + name for scope in ('', prefix) for name in excluded_names}
    order = [prefix + 'Roguelike@' + name for name in ('GamePass', 'MissionFailedFlag2', 'Continue')]
    order += [node for node in resume_routes(settings.resource_root(), theme) if node not in excluded and node not in order]
    tasks = {prefix + 'Roguelike@Begin': {'algorithm': 'JustReturn', 'next': order}}
    tasks[prefix + 'Roguelike@Continue'] = {'next': [node for node in order if node != prefix + 'Roguelike@Continue']}
    for name in ('Roguelike@ExitThenAbandon', 'Roguelike@ExitThenAbandon_ToHardest', 'Roguelike@Abandon'):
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

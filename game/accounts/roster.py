"""Build and query the current-account roster from a completed MAA OperBox scan."""
import argparse
import json
import os
import re
from collections import Counter
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

from ..config import DATA, file_lock, read_json, write_bytes, write_json
from ..errors import InterventionRequired
from ..operations.downloads import fetch_bytes, public_url

ACCOUNT = DATA / 'accounts/current'
CATALOG = DATA / 'catalog/prts-operators.json'
SOURCE = 'https://prts.wiki/w/' + quote('干员一览')
PLAINTEXT_UID_KEYS = {'uid', 'verified_uid', 'raw_uid', 'plaintext_uid', 'uid_raw', 'uid_plaintext'}
BINDING_FIELDS = {'uid_sha256', 'uid_masked', 'verified_binding'}


def account_metadata(key, previous=None):
    metadata = {name: value for name, value in (previous or {}).items() if name.casefold() not in PLAINTEXT_UID_KEYS}
    metadata['key'] = key
    metadata.setdefault('identity_verified', False)
    if BINDING_FIELDS.intersection(metadata):
        metadata['description'] = '已绑定 UID；同步时核对首页账号'
    else:
        metadata.setdefault('description', '当前 MuMu 账号，尚未绑定 UID；切换账号后须另建档案')
    return metadata


class OperatorParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.operators = {}

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        operator_id, name = fields.get('data-char-id'), fields.get('data-zh')
        if tag != 'div' or not operator_id or not name:
            return
        self.operators[operator_id] = {
            'name': name,
            'profession': fields.get('data-profession'),
            'branch': fields.get('data-subprofession'),
            'position': fields.get('data-position'),
            'tags': (fields.get('data-tag') or '').split(),
            'wiki_url': 'https://prts.wiki/w/' + quote(name),
        }


def refresh_catalog():
    raw, _ = fetch_bytes(public_url(SOURCE), urlopen)
    if raw is None:
        raise ValueError('The roster download returned no page')
    parser = OperatorParser()
    parser.feed(raw.decode('utf-8'))
    if len(parser.operators) < 300:
        raise ValueError('PRTS page structure changed or incomplete; refusing catalog update')
    write_json(CATALOG, {'source': SOURCE, 'retrieved_at': datetime.now(UTC).isoformat(),
                         'operators': parser.operators})


def metadata_for_scan(catalog, operator_ids=()):
    """Refresh managed catalogs weekly and merge current game-table fields by ID."""
    if catalog.get('source') != SOURCE:
        return catalog, []
    from ..battle.intel import BASE, TABLES, download, root, table
    from ..config import option
    warnings = []
    days = int(option('MAA_AGENT_METADATA_MAX_AGE_DAYS', 7))
    try:
        age = datetime.now(UTC) - datetime.fromisoformat(catalog['retrieved_at']).astimezone(UTC)
        expired = age.total_seconds() > days * 86400
    except (KeyError, ValueError):
        expired = True
    if expired:
        try:
            refresh_catalog()
            catalog = read_json(CATALOG)
        except (OSError, ValueError) as error:
            warnings.append(f'PRTS metadata refresh: {error}')
    path = root() / TABLES['character_table']
    cached = {}
    try:
        cached = table('character_table', required=False)
        missing = set(operator_ids) - set(cached)
        if missing or not path.is_file() or datetime.now(UTC).timestamp() - path.stat().st_mtime > days * 86400:
            characters = download(TABLES['character_table'], path)
        else:
            characters = cached
    except (OSError, ValueError) as error:
        warnings.append(f'Game character metadata refresh: {error}')
        characters = cached
    professions = {'PIONEER': '先锋', 'WARRIOR': '近卫', 'TANK': '重装', 'SNIPER': '狙击',
                   'CASTER': '术师', 'MEDIC': '医疗', 'SUPPORT': '辅助', 'SPECIAL': '特种'}
    for key, char in characters.items():
        if not key.startswith('char_') or not isinstance(char, dict) or not char.get('name'):
            continue
        metadata = catalog['operators'].setdefault(key, {'name': char['name']})
        for field, value in (('profession', professions.get(char.get('profession', ''))),
                             ('position', char.get('position')), ('branch', char.get('subProfessionId')),
                             ('tags', char.get('tagList', []))):
            if not metadata.get(field):
                metadata[field] = value
        metadata.update(english_name=char.get('appellation'), branch_id=char.get('subProfessionId'),
                        level_caps=[phase['maxLevel'] for phase in char.get('phases', [])],
                        metadata_sources=[catalog['source'], BASE + TABLES['character_table']])
        if char.get('spTargetType') == 'ROGUE' and char.get('spTargetId') == 'rogue_5':
            metadata['special_training'] = {'theme': 'JieGarden', 'route': 'roguelike_special_training',
                                            'reminder': 'Inspect the special-operator training page; retain its separately verified skill and promotion facts'}
    catalog['metadata_sources'] = [catalog['source'], BASE + TABLES['character_table']]
    catalog['game_data_retrieved_at'] = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat() if path.is_file() else None
    write_json(CATALOG, catalog)
    return catalog, warnings


def completed_scan(log):
    decoder = json.JSONDecoder()
    matches = list(re.finditer(r'OperBox: (\{)', log))
    if not matches:
        raise ValueError('No OperBox events found in CLI log; run with -vv')
    event = decoder.raw_decode(log[matches[-1].start(1):])[0]
    if event.get('what') != 'OperBoxInfo' or event['details'].get('done') is not True:
        raise ValueError('Latest scan is incomplete; refusing to overwrite the roster')
    return event


def _operator_order(operator):
    return -operator['elite'], -operator['rarity'], -operator['level'], operator['name']


def build_roster(event, catalog, observed_at):
    details = event['details']
    if details.get('done') is not True:
        raise ValueError('Scan must be complete')
    operators = []
    ids = set()
    for operator in details['own_opers']:
        if operator['id'] in ids:
            raise ValueError('Duplicate operator id')
        ids.add(operator['id'])
        if not (operator['own'] is True and type(operator['elite']) is int and 0 <= operator['elite'] <= 2
                and type(operator['level']) is int and operator['level'] >= 1):
            raise ValueError('Invalid ownership or promotion data')
        metadata = catalog['operators'].get(operator['id'], {})
        operators.append({**operator, 'profession': metadata.get('profession'),
                          'branch': metadata.get('branch'), 'position': metadata.get('position'),
                          'tags': metadata.get('tags', []), 'wiki_url': metadata.get('wiki_url'),
                          'skill_level': None, 'masteries': None, 'modules': None,
                          'metadata_status': 'matched_by_id' if metadata else 'unmatched'})
        for field in ('english_name', 'branch_id', 'level_caps', 'special_training', 'metadata_sources'):
            if field in metadata:
                operators[-1][field] = metadata[field]
    operators.sort(key=_operator_order)
    unresolved = []
    aliases = []
    for entry in details['all_opers']:
        if not entry.get('own') or entry['id'] in ids:
            continue
        same_name = [o for o in operators if o['name'] == entry['name'] and o['rarity'] == entry['rarity']]
        if len(same_name) == 1:
            aliases.append({'catalog_id': entry['id'], 'observed_id': same_name[0]['id'],
                            'name': entry['name'], 'basis': 'same_name_and_rarity; distinct upstream IDs retained'})
        else:
            unresolved.append(entry)
    return {'schema_version': 1, 'account': account_metadata('current'),
            'observed_at': observed_at, 'scan_complete': True,
            'ownership_source': 'MAA OperBox', 'metadata_source': catalog['source'],
            'metadata_sources': catalog.get('metadata_sources', [catalog['source']]),
            'game_data_retrieved_at': catalog.get('game_data_retrieved_at'),
            'catalog_retrieved_at': catalog['retrieved_at'], 'operators': operators,
            'owned_without_details': unresolved,
            'ownership_alias_candidates': aliases,
            'recognition_limitations': ['MAA 图像识别可能误识别；done 仅表示扫描流程完成',
              '技能等级、专精、模组另行确认；替换需要比较战术作用',
              '各形态的持有与解锁情况需分别核验']}


def retain_confirmed_details(current, previous):
    if not previous:
        return
    old = {operator['id']: operator for operator in previous['operators']}
    detailed_ids = {operator['id'] for operator in current['operators']}
    owned_ids = detailed_ids | {operator['id'] for operator in current.get('owned_without_details', [])}
    owned_ids.update(alias['catalog_id'] for alias in current.get('ownership_alias_candidates', []))
    previous_unknown = {operator['id']: operator for operator in previous.get('owned_without_details', [])}
    missing_detailed = [op for key, op in old.items() if key not in detailed_ids]
    missing_unknown = [op for key, op in previous_unknown.items() if key not in owned_ids]
    missing = missing_detailed + missing_unknown
    if missing:
        prev_total = len(old) + len(previous_unknown)
        missing_count = len(missing)
        names = ', '.join(f"{op['name']} ({op['id']})" for op in missing[:10])
        if missing_count > 10:
            names += ', …'
        if not (prev_total >= 50 and missing_count <= 2 and (prev_total - missing_count) / prev_total >= .98
                and current['operators']):
            raise ValueError('Reduced scan coverage: clear operator filters and rescan the complete roster; '
                             f'missing {missing_count} of {prev_total}: {names}')
        current['operators'].extend(op.copy() for op in missing_detailed)
        current['operators'].sort(key=_operator_order)
        # A formerly detailed operator can still appear in the new scan's ownership-only list.
        detailed_ids.update(old)
        current['owned_without_details'] = [
            op for op in current.get('owned_without_details', []) if op['id'] not in detailed_ids]
        current['owned_without_details'].extend(op.copy() for op in missing_unknown)
        current['retained_missing_operators'] = [
            {'id': op['id'], 'name': op['name'], 'reason': 'ocr_drop_retained_from_previous'} for op in missing]
        current.setdefault('warnings', []).append(
            f'OCR missed {missing_count} of {prev_total} operators. Retained previous records: {names}')
    for operator in current['operators']:
        for field in ('skill_level', 'masteries', 'modules', 'detail_observations', 'training_verified_at', 'training_evidence'):
            if old.get(operator['id'], {}).get(field) is not None:
                operator[field] = old[operator['id']][field]


def retention_fields(roster):
    return {key: roster[key] for key in ('retained_missing_operators', 'warnings') if key in roster}


def lookup(roster, all_opers, name):
    owned = next((o for o in roster['operators'] if name in (o['name'], o['id'])), None)
    if owned:
        return {'status': 'owned_e2' if owned['elite'] >= 2 else 'owned_below_e2', 'operator': owned}
    known = next((o for o in roster.get('owned_without_details', []) if name in (o['name'], o['id'])), None)
    if known is None:
        known = next((o for o in all_opers if name in (o['name'], o['id'])), None)
    if known and known.get('own') is True:
        return {'status': 'owned_details_unknown', 'operator': known}
    if known and known.get('own') is False:
        return {'status': 'not_owned_in_scan', 'operator': known}
    return {'status': 'unknown', 'name': name}


def summary_text(roster, depot=None):
    elite = [o for o in roster['operators'] if o['elite'] >= 2]
    lines = ['# 当前账号精二干员', '', f'扫描时间：{roster.get("observed_at", "待确认")}。精二 {len(elite)} 名；已拥有 {len(roster["operators"])} 名。',
             '', '等级和精英阶段来自 MAA 识别；技能、专精和模组以 roster.json 中已确认记录为准。']
    if depot is not None:
        lines.extend(['', f'仓库同步时间：{depot.get("observed_at", "待确认")}；物品种类：{len(depot.get("items", {}))}。'])
    lines.extend(['', '| 干员 | 星级 | 等级 | 职业 | 分支 |', '|---|---:|---:|---|---|'])
    for operator in elite:
        lines.append(f'| {operator["name"]} | {operator["rarity"]} | 精二 {operator["level"]} | '
                     f'{operator.get("profession") or "待确认"} | {operator.get("branch") or "待确认"} |')
    lines.extend(['', '完整持有名单见 roster.json，精二子集见 elite2.json，仓库事实见 depot.json。',
                  '战术替换须比较技能、射程、阻挡、费用和时序。',
                  '', f'资料来源：[PRTS 干员一览]({SOURCE})。流程见 docs/onboarding.md。'])
    return '\n'.join(lines) + '\n'


def write_summary(account, roster, depot=None):
    content = summary_text(roster, depot).replace('\n', os.linesep).encode('utf-8')
    write_bytes(Path(account) / 'README.md', content)


def import_scan(log_path, account_dir=None):
    account = Path(account_dir) if account_dir else ACCOUNT
    with file_lock(account / '.account.lock'):
        return _import_scan(log_path, account)


def _import_scan(log_path, account):
    path = account / 'roster.json'
    previous = read_json(path) if path.exists() else None
    metadata = (previous or {}).get('account', {})
    if BINDING_FIELDS.intersection(metadata) or BINDING_FIELDS.intersection(previous or {}):
        raise InterventionRequired('identity_not_verified: use sync-account to update a UID-bound roster')
    text = log_path.read_text(encoding='utf-8-sig')
    event = completed_scan(text)
    stamps = re.findall(r'\[([^\]]+) INFO \] OperBox:', text)
    stamp = stamps[-1] if stamps else datetime.now(UTC).isoformat()
    catalog = read_json(CATALOG)
    roster = build_roster(event, catalog, stamp + ' (host local time)')
    if previous is not None:
        roster['account'] = account_metadata(metadata.get('key', 'current'), metadata)
        retain_confirmed_details(roster, previous)
    roster['evidence'] = {'cli_log': str(log_path.resolve()),
                          'raw_scan': 'scan.json'}
    write_json(account / 'scan.json', event)
    write_json(account / 'roster.json', roster)
    elite = [o for o in roster['operators'] if o['elite'] >= 2]
    write_json(account / 'elite2.json', {**{k: v for k, v in roster.items() if k != 'operators'}, 'operators': elite})
    lines = ['# 当前账号精二干员', '', f'扫描时间：{roster["observed_at"]}。精二 {len(elite)} 名；已记录拥有 {len(roster["operators"])} 名。',
             '', '等级和精英阶段来自 MAA 截图识别；职业/分支来自 PRTS，按干员 ID 关联。技能、专精和模组以 roster.json 中已确认记录为准。',
             '', '| 干员 | 星级 | 等级 | 职业 | 分支（副职业） | 标签 |', '|---|---:|---:|---|---|---|']
    for o in elite:
        lines.append(f'| {o["name"]} | {o["rarity"]} | 精二 {o["level"]} | {o.get("profession") or "待确认"} | {o.get("branch") or "待确认"} | {"、".join(o.get("tags", []))} |')
    lines.extend(['', '## 数据范围', '', '全部已拥有名单见 `roster.json`，精二子集见 `elite2.json`；原始识别结果见 `scan.json`。',
                  '缺员判断应先查询全量名单，区分未拥有、拥有但未精二、识别未知。',
                  '战术替换须比较技能、射程、阻挡、费用、时序等条件。',
                  '', f'资料来源：[PRTS 干员一览]({SOURCE})。更新流程见仓库 `docs/onboarding.md`。'])
    if roster['owned_without_details']:
        lines.extend(['', '## 需要补查', '', '确认拥有但练度详情未识别：' + '、'.join(o['name'] for o in roster['owned_without_details']) + '。补查完成后更新精二子集。'])
    (account / 'README.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    result = {'owned': len(roster['operators']), 'elite2': len(elite),
              'elite2_by_profession': dict(Counter(o.get('profession') for o in elite)),
              'unmatched': [o['name'] for o in roster['operators'] if o.get('metadata_status') == 'unmatched'],
              **retention_fields(roster)}
    print(json.dumps(result, ensure_ascii=True))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('refresh-catalog')
    imp = sub.add_parser('import-scan')
    imp.add_argument('log', type=Path)
    query = sub.add_parser('query')
    query.add_argument('name')
    args = parser.parse_args()
    if args.command == 'refresh-catalog':
        refresh_catalog()
    elif args.command == 'import-scan':
        import_scan(args.log)
    else:
        roster = read_json(ACCOUNT / 'roster.json')
        event = read_json(ACCOUNT / 'scan.json')
        print(json.dumps(lookup(roster, event['details']['all_opers'], args.name), ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()

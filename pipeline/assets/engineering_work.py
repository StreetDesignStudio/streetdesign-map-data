"""Private, reproducible operator sheets. CSV edits have no write path to production."""
import csv
import io
from collections import defaultdict
import engineering
from crosswalk_audit import FIRST
from placement import require


def cell(value):
    if isinstance(value,(list,tuple)):
        value=' | '.join(map(str,value))
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):
        return "'"+value
    return value


def table(rows):
    out=io.StringIO(newline='')
    writer=csv.writer(out)
    keys=list(rows[0])
    writer.writerow(keys)
    for row in rows:
        require(keys==list(row),'Inconsistent operator sheet')
        writer.writerow([cell(v) for v in row.values()])
    return out.getvalue().encode('utf-8-sig')


def files(records):
    tasks=defaultdict(list)
    for (stream,k),row in records.items():
        if stream=='check':
            tasks[row['arm']].append(dict(task_id=k,**row))
    sites=[n for s,n in records if s=='junction']
    sites.sort(key=lambda n:(FIRST.index(n) if n in FIRST else len(FIRST),
                             records['junction',n]['pilot']!='Westwood Blvd',n))
    summary=[]
    work=[]
    for node in sites:
        j=records['junction',node]
        for a in sorted(j['legs']):
            arm=records['arm',a]
            c=records['control',a]
            p=records['prior',a]
            model=p['model'] or {}
            rows=sorted(tasks[a],key=engineering.order)
            require((len(rows)==len(engineering.RULES) if j['kind']=='junction' else not rows),
                    'Unexpected approach work count')
            identity=dict(pilot=j['pilot'],intersection=j['cross'],junction_id=node,approach=a,
                          road=arm['street'],inbound_deg=c['inbound_deg'],node_lon=j['xy'][0],
                          node_lat=j['xy'][1],node_type=j['kind'],network_flags=j['issues'])
            summary.append(dict(**identity,control_cue=c['control'],control_questions=c['search'],
                control_flags=c['flags'],stop_yield_rows=c['sign_rows'],signals=c['signal_rows'],
                model_link=p['status'],model_width_ft=model.get('curb_to_curb_ft'),
                model_balance_ft=model.get('width_residual_ft'),model_lanes=model.get('fused_lanes'),
                historical_image_count=model.get('aerial_observed_lanes') or None,
                historical_occlusion=model.get('occlusion_fraction'),
                site_pattern_cues=records['site_style',node]['types'],paths=arm['paths'],
                all_checks=len(rows),passed=sum(t['complete'] for t in rows),
                reconcile=sum(t['interpretation']['priority']=='reconcile' for t in rows if not t['complete']),
                next_step=('Check connectivity and level' if not rows else
                           'Inspect all outstanding subjects' if any(not t['complete'] for t in rows)
                           else 'Check connecting transitions')))
            for t in rows:
                e=t['interpretation']
                rule=records['criterion',t['kind']]
                work.append(dict(**identity,task_id=t['task_id'],subject=t['kind'],
                     result='inspected' if t['complete'] else 'held',judgment=t['judgment'],
                     assignment=e['priority'],search=e['acquisition']['action'],check=rule['search'],
                     references=rule['lookups'],profile=rule['profile'],issues=e['flags'],
                     nearby_candidates=t['records'],accepted_views=t['views'],holds=t['holds'],
                     fingerprint=t['version'],context_version=e['version']))
    require(len(summary)==len({x['approach'] for x in summary})==sum(s=='arm' for s,_ in records)
            and len(work)==sum(s=='check' for s,_ in records),'Lost approach or check')
    return [('approaches.csv',table(summary)),('inspection.csv',table(work))]

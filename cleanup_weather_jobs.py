"""Remove obsolete, verified Weather Lab schedules while preserving live tasks."""
import argparse
import json
import os
import subprocess
from urllib.parse import urlsplit
from verify_weather_release import check_hourly

PROJECT = os.environ.get('WEATHER_LAB_PROJECT', 'weather-lab-rebuild-261208')
REGION = 'us-central1'
PARENT = f'projects/{PROJECT}/locations/{REGION}/jobs/'
ACCOUNT = f'weather-scheduler@{PROJECT}.iam.gserviceaccount.com'
REQUIRED = {
    'weather-live-metar-clouds': 'metar-clouds',
    'weather-live-radar': 'radar-KMPX',
    'weather-live-satellite': 'satellite',
    'weather-live-forecast': 'forecast',
    'weather-live-air-quality': 'air-quality',
}
# Older jobs with this name predate the weather-live-* naming convention.
LEGACY_NAMES = {'weather-hourly'}
RETIRED_TARGETS = {'weather-live-current': 'current-hourly', 'weather-live-hrmetar': 'hrmetar',
                   'weather-live-rapmetar': 'rapmetar', 'weather-live-hourly': 'hourly', 'weather-live-lamp': 'lamp',
                   'weather-live-nbm': 'nbm', 'weather-live-nbm-grid': 'nbm-grid',
                   'weather-live-nbm-text': 'nbm-text'}


def gcloud(*args, output=True):
    result = subprocess.run(['gcloud', *args, '--project='+PROJECT], check=True,
                            text=True, capture_output=output)
    return json.loads(result.stdout) if output else None


def jobs():
    return gcloud('scheduler', 'jobs', 'list', '--location='+REGION, '--format=json')


def configuration(job):
    return {k: job.get(k) for k in ('name','description','state','schedule','timeZone',
                                   'httpTarget','pubsubTarget','appEngineHttpTarget',
                                   'retryConfig','attemptDeadline')}


def owned(job, collector):
    target = job.get('httpTarget', {})
    uri = urlsplit(target.get('uri', ''))
    base = urlsplit(collector)
    token = target.get('oidcToken', {})
    return (uri.scheme == base.scheme == 'https' and uri.netloc == base.netloc
            and uri.path.startswith('/collect/') and not uri.query and not uri.fragment
            and target.get('httpMethod') == 'POST'
            and token.get('serviceAccountEmail') == ACCOUNT
            and token.get('audience') == collector)


def plan(rows, collector, *, include_duplicates=False):
    by_name = {r['name'].removeprefix(PARENT): r for r in rows if r['name'].startswith(PARENT)}
    for name, endpoint in REQUIRED.items():
        row = by_name.get(name)
        if not row or row.get('state') != 'ENABLED' or not owned(row, collector):
            raise ValueError('Required schedule is missing, paused or not verified: '+name)
        if row['httpTarget']['uri'] != collector+'/collect/'+endpoint:
            raise ValueError('Required schedule has an unexpected endpoint: '+name)
    remove, leave = [], []
    required_by_uri = {by_name[name]['httpTarget']['uri']: by_name[name] for name in REQUIRED}
    for name, row in by_name.items():
        if name in REQUIRED:
            continue
        uri = row.get('httpTarget', {}).get('uri')
        required_job = required_by_uri.get(uri)
        duplicate = include_duplicates and required_job and all(
            row.get(key) == required_job.get(key)
            for key in ('schedule', 'timeZone', 'httpTarget', 'retryConfig', 'attemptDeadline')
        )
        if ((required_job and not duplicate) or
                (name in RETIRED_TARGETS and uri != collector+'/collect/'+RETIRED_TARGETS[name])):
            leave.append(row)
            continue
        if ((name.startswith('weather-live-') or name in LEGACY_NAMES)
                and row.get('state') in ('ENABLED','PAUSED') and owned(row, collector)):
            remove.append(row)
        else:
            leave.append(row)
    return sorted(remove, key=lambda r:r['name']), leave


def service(name):
    row = gcloud('run','services','describe',name,'--region='+REGION,'--format=json')
    if not any(c['type']=='Ready' and c['status']=='True' for c in row['status']['conditions']):
        raise ValueError('Cloud Run service is not ready: '+name)
    return row['status']['url']


def cleanup(apply=False, only_job=None, *, pause_obsolete=False):
    if only_job in REQUIRED:
        raise ValueError('Schedule is still required: '+only_job)
    collector = service('weather-collector')
    web = service('weather-lab')
    check_hourly(web)
    before = jobs()
    remove, leave = plan(before, collector, include_duplicates=pause_obsolete)
    if only_job is not None:
        target = PARENT + only_job
        if any(row['name'] == target for row in leave):
            raise ValueError('Cannot verify ownership of schedule: '+only_job)
        remove = [row for row in remove if row['name'] == target]
    if pause_obsolete:
        remove = [row for row in remove if row.get('state') == 'ENABLED']
    for name in REQUIRED:
        print('KEEP', name, flush=True)
    for row in remove:
        print('PAUSE' if pause_obsolete else 'REMOVE', row['name'].split('/')[-1], flush=True)
    for row in leave:
        print('KEEP (retirement not verified)', row['name'].split('/')[-1], flush=True)
    if not apply:
        print('Preview only. Run with --apply to make the listed changes.')
        return
    required_before = {r['name']: configuration(r) for r in before if r['name'].split('/')[-1] in REQUIRED}
    for row in remove:
        # Stop if any required job or candidate was edited during cleanup.
        fresh = jobs()
        fresh_remove, _ = plan(fresh, collector, include_duplicates=pause_obsolete)
        indexed = {r['name']: r for r in fresh}
        if any(configuration(indexed[name]) != config for name, config in required_before.items()):
            raise ValueError('Required schedule changed during cleanup; stopped')
        if row['name'] not in indexed:
            continue
        if indexed[row['name']] not in fresh_remove or configuration(indexed[row['name']]) != configuration(row):
            raise ValueError('Candidate changed during cleanup; stopped: '+row['name'])
        action = 'pause' if pause_obsolete else 'delete'
        gcloud('scheduler','jobs',action,row['name'],'--location='+REGION,'--quiet',output=False)
    remaining = jobs()
    leftovers, _ = plan(remaining, collector, include_duplicates=pause_obsolete)
    if only_job is not None:
        leftovers = [row for row in remaining if row['name'] == target]
    if pause_obsolete:
        leftovers = [row for row in leftovers if row.get('state') == 'ENABLED']
    if leftovers:
        raise ValueError('Obsolete owned jobs remain; rerun after inspecting the output')
    after = {r['name']: configuration(r) for r in remaining if r['name'].split('/')[-1] in REQUIRED}
    if after != required_before:
        raise ValueError('A required schedule changed; inspect Cloud Scheduler')
    print(f'Cleanup complete. All {len(REQUIRED)} required schedules are enabled and unchanged.', flush=True)


def revision_plan(info, revisions, scheduled_uris=()):
    """Protect all traffic-serving/latest revisions and externally scheduled tags."""
    status=info['status']
    active={t['revisionName']:int(t.get('percent',0)) for t in status['traffic'] if t.get('percent')}
    if sum(active.values())!=100:
        raise ValueError('Service traffic is not a verified 100-percent assignment')
    protected=set(active)|{status.get('latestReadyRevisionName'),status.get('latestCreatedRevisionName')}
    tags=status.get('traffic',[])
    for tag in tags:
        if tag.get('url') and any(uri.startswith(tag['url']+'/') or uri==tag['url'] for uri in scheduled_uris):
            protected.add(tag['revisionName'])
    names={r['metadata']['name'] for r in revisions}
    if not set(active)<=names:
        raise ValueError('Active revisions could not be found; no revisions will be deleted')
    remove=sorted(names-protected)
    remove_tags=[t['tag'] for t in tags if t.get('tag') and t['revisionName'] in remove]
    return active, remove, remove_tags


def cleanup_revisions(apply=False, *, untag_only=False):
    rows=jobs()
    plan(rows,service('weather-collector'))
    uris=[r.get('httpTarget',{}).get('uri','') for r in rows]
    for name in ('weather-lab','weather-collector'):
        info=gcloud('run','services','describe',name,'--region='+REGION,'--format=json')
        revisions=gcloud('run','revisions','list','--service='+name,'--region='+REGION,'--format=json')
        active,remove,tags=revision_plan(info,revisions,uris)
        if any(not r.startswith(name+'-') for r in remove):
            raise ValueError('Unexpected revision identity; stopped')
        print(name+': '+str(len(tags if untag_only else remove))+
              (' unused revision tags' if untag_only else ' obsolete deployment versions'),flush=True)
        if not apply or not remove:
            continue
        if untag_only:
            if tags:
                gcloud('run','services','update-traffic',name,'--region='+REGION,
                       '--remove-tags='+','.join(tags),output=False)
                final=gcloud('run','services','describe',name,'--region='+REGION,'--format=json')
                final_active,_,final_tags=revision_plan(final,revisions,uris)
                if final_active!=active or set(tags).intersection(final_tags):
                    raise ValueError('Cloud Run routing changed unexpectedly during tag cleanup: '+name)
            continue
        if tags:
            # Preserve the exact current traffic percentages; remove old tag URLs.
            assignment=','.join(k+'='+str(v) for k,v in sorted(active.items()))
            gcloud('run','services','update-traffic',name,'--region='+REGION,
                   '--to-revisions='+assignment,'--remove-tags='+','.join(tags),output=False)
        for revision in remove:
            fresh=gcloud('run','services','describe',name,'--region='+REGION,'--format=json')
            fresh_active,still_removable,_=revision_plan(fresh,revisions,uris)
            if fresh_active!=active or revision not in still_removable:
                raise ValueError('Deployment changed during cleanup; stopped')
            print('REMOVE revision',revision,flush=True)
            gcloud('run','revisions','delete',revision,'--region='+REGION,'--quiet',output=False)
        remaining=gcloud('run','revisions','list','--service='+name,'--region='+REGION,'--format=json')
        final=gcloud('run','services','describe',name,'--region='+REGION,'--format=json')
        if revision_plan(final,remaining,uris)[0]!=active:
            raise ValueError('Unexpected traffic change; inspect service')
    if untag_only:
        print('Unused revision tags removed.' if apply else 'Revision tag cleanup preview only.',flush=True)
    else:
        print('Current and latest deployment versions retained; old rollback versions removed.' if apply else 'Revision cleanup preview only.',flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    revisions = parser.add_mutually_exclusive_group()
    revisions.add_argument('--old-revisions',action='store_true',help='Also remove unused old deployment versions')
    revisions.add_argument('--untag-unused',action='store_true',help='Detach unused revision URLs and keep rollback revisions')
    parser.add_argument('--pause-obsolete',action='store_true',help='Pause obsolete schedules and exact duplicates')
    parser.add_argument('--only-job', help='Limit schedule cleanup to this obsolete job')
    args=parser.parse_args()
    cleanup(args.apply, args.only_job, pause_obsolete=args.pause_obsolete)
    if args.old_revisions or args.untag_unused:
        cleanup_revisions(args.apply, untag_only=args.untag_unused)

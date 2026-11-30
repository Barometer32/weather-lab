"""Configure schedules used by the current Weather Lab site."""
import subprocess
from cleanup_weather_jobs import ACCOUNT, PROJECT, REGION, REQUIRED, jobs, owned, service

LAMP_JOB = 'weather-live-hourly'
LAMP_SCHEDULE = '0 * * * *'
LAMP_OPTIONS = ['--schedule='+LAMP_SCHEDULE, '--time-zone=Etc/UTC', '--attempt-deadline=60s',
                '--max-retry-attempts=3', '--min-backoff=60s', '--max-backoff=240s']

def plan(rows, collector):
    indexed = {row['name'].split('/')[-1]: row for row in rows}
    commands = []
    common = ['--project='+PROJECT, '--location='+REGION]
    for name, endpoint in REQUIRED.items():
        old = indexed.get(name)
        if old:
            if not owned(old, collector) or old['httpTarget']['uri'] != collector+'/collect/'+endpoint:
                raise ValueError('Unexpected target for required schedule: '+name)
            if old.get('state') not in ('ENABLED','PAUSED'):
                raise ValueError('Unexpected schedule state: '+name)
            schedule = {'weather-live-metar-clouds':'*/2 * * * *',
                        'weather-live-forecast':'*/5 * * * *'}.get(name)
            if name == LAMP_JOB:
                retry = old.get('retryConfig', {})
                if (old.get('schedule') != LAMP_SCHEDULE or old.get('timeZone') != 'Etc/UTC'
                        or old.get('attemptDeadline') != '60s' or retry.get('retryCount') != 3
                        or retry.get('minBackoffDuration') != '60s' or retry.get('maxBackoffDuration') != '240s'):
                    commands.append(['gcloud','scheduler','jobs','update','http',name,*common,*LAMP_OPTIONS])
            elif schedule and old['schedule'] != schedule:
                commands.append(['gcloud','scheduler','jobs','update','http',name,*common,'--schedule='+schedule])
            if old['state'] == 'PAUSED':
                commands.append(['gcloud','scheduler','jobs','resume',name,*common])
        elif name == LAMP_JOB:
            commands.append(['gcloud','scheduler','jobs','create','http',name,*common,*LAMP_OPTIONS,
                             '--http-method=POST','--uri='+collector+'/collect/'+endpoint,
                             '--oidc-service-account-email='+ACCOUNT,'--oidc-token-audience='+collector])
        else:
            raise ValueError('Required schedule is missing: '+name)
    return commands


if __name__ == '__main__':
    for command in plan(jobs(), service('weather-collector')):
        subprocess.run(command, check=True)

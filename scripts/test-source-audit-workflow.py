"""Static/behavioral regression for the draft-only audit job boundary."""
from pathlib import Path
import re, textwrap, datetime as dt
workflow=Path(__file__).resolve().parents[1]/'.github/workflows/model-hourly.yml'
text=workflow.read_text()
# Valid GitHub Actions timeout contexts: github, inputs. Default 360 min
# applies to every non-draft/non-audit execution just as before.
timeout="${{ github.event_name == 'workflow_dispatch' && inputs.mode == 'source_audit' && github.repository == 'colinheinz07-spec/Wetter-App' && github.ref == 'refs/heads/dot/source-control-inventory-state-contract-20261227' && 4 || 360 }}"
assert f'    timeout-minutes: {timeout}' in text
assert 'concurrency:\n  group: model-hourly-${{ github.event_name }}\n  cancel-in-progress: false' in text
assert text.count('\n  verify:\n')==1 and text.count('\n  coordinate:\n')==1
assert "if: github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main' && inputs.mode != 'dry_run' && inputs.mode != 'source_audit'" in text
assert 'options: [hourly, source_probe, dry_run, source_audit]' in text
pre=text.index('- name: Reject expired or non-draft source audit before checkout')
checkout=text.index('- uses: actions/checkout@v4')
prior=text.index('- name: Verify exact prior audit-only checkpoint or explicit bootstrap')
before=text.index('- name: Reject expired audit before checkpoint upload')
upload=text.index('- name: Upload one immutable audit-only checkpoint (one day)')
after=text.index('- name: Reject audit if checkpoint upload missed the slot')
assert pre<checkout<prior<before<upload<after<text.index('\n  coordinate:')
assert "if: github.event_name == 'workflow_dispatch' && inputs.mode == 'source_audit'" in text[pre:checkout]
for start,end in [(before,upload),(after,text.index('\n  coordinate:'))]:
    step=text[start:end]
    assert "inputs.mode == 'source_audit'" in step and "github.ref == 'refs/heads/dot/source-control-inventory-state-contract-20261227'" in step
    assert 'python scripts/source-audit-artifact.py guard' in step and 'GH_TOKEN:' not in step and 'always()' not in step
assert 'overwrite: false' in text[upload:after] and 'retention-days: 1' in text[upload:after]
m=re.search(r"python - <<'PY'\n([\s\S]*?)\n          PY",text[pre:checkout])
assert m
g={'__name__':'test_only'}
exec(textwrap.dedent(m.group(1)),g)
valid=g['valid']
repo='colinheinz07-spec/Wetter-App';branch='refs/heads/dot/source-control-inventory-state-contract-20261227'
slot='2026-12-27T19:05:00.000Z';epoch=int(dt.datetime.fromisoformat(slot.replace('Z','+00:00')).timestamp()*1000)
env={'GITHUB_REPOSITORY':repo,'GITHUB_REF':branch,'GITHUB_WORKFLOW_REF':repo+'/.github/workflows/model-hourly.yml@'+branch,'GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_RUN_ATTEMPT':'1','MODEL_MODE':'source_audit','MODEL_SLOT_UTC':slot,'AUDIT_SEQUENCE':'1','AUDIT_PRIOR_RUN_ID':''}
event={'inputs':{'mode':'source_audit','slot_utc':slot,'audit_sequence':'1','audit_prior_run_id':''}}
assert valid(env,event,epoch)
assert valid(env,event,epoch+299999)
assert not valid(env,event,epoch+300000)
assert not valid(env,event,epoch-1)
for bad in [{'GITHUB_REF':'refs/heads/main'},{'GITHUB_REPOSITORY':'other/repo'},{'GITHUB_RUN_ATTEMPT':'2'},{'GITHUB_EVENT_NAME':'pull_request'},{'MODEL_MODE':'hourly'},{'MODEL_MODE':'source_probe'},{'MODEL_MODE':'dry_run'},{'AUDIT_SEQUENCE':'2'},{'AUDIT_PRIOR_RUN_ID':'99'}]:
    assert not valid({**env,**bad},event,epoch)
for forbidden in ['2026-12-27T19:00:00.000Z','2026-12-27T19:55:00.000Z','2026-12-27T19:10:00.000Z','2026-12-27T19:50:00.000Z','2026-12-27T19:06:00.000Z','2026-12-99T19:05:00.000Z']:
    assert not valid({**env,'MODEL_SLOT_UTC':forbidden},{'inputs':{**event['inputs'],'slot_utc':forbidden}},epoch)
env2={**env,'MODEL_SLOT_UTC':'2026-12-27T19:10:00.000Z','AUDIT_SEQUENCE':'2','AUDIT_PRIOR_RUN_ID':'123'}
event2={'inputs':{**event['inputs'],'slot_utc':env2['MODEL_SLOT_UTC'],'audit_sequence':'2','audit_prior_run_id':'123'}}
epoch2=epoch+300000
assert valid(env2,event2,epoch2+120000)
assert not valid({**env2,'AUDIT_PRIOR_RUN_ID':''},{'inputs':{**event2['inputs'],'audit_prior_run_id':''}},epoch2)
assert not valid({**env2,'MODEL_SLOT_UTC':slot},{'inputs':{**event2['inputs'],'slot_utc':slot}},epoch)
env3={**env2,'MODEL_SLOT_UTC':'2026-12-27T19:15:00.000Z','AUDIT_SEQUENCE':'3'}
event3={'inputs':{**event2['inputs'],'slot_utc':env3['MODEL_SLOT_UTC'],'audit_sequence':'3'}}
assert valid(env3,event3,epoch2+300000)
assert not valid({**env3,'MODEL_SLOT_UTC':'2026-12-27T19:20:00.000Z'},{'inputs':{**event3['inputs'],'slot_utc':'2026-12-27T19:20:00.000Z'}},epoch2+600000)
print('PASS source audit-only 4-minute verify timeout, normal default360, pre-checkout and pre/post-upload slot guards; no network or dispatch')

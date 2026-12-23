import pytest
from app.services.ai.diagnosis import StructuredDiagnosis,DiagnosisValidationError,validate_diagnosis_against_evidence
from app.services.ai.schemas import DiagnosticEvidence

def test_explicit_tcp_failure_cannot_be_grounded_only_in_tcp_pass():
    proof = DiagnosticEvidence(id='connection.proxy.tcp',category='connection',name='Local proxy TCP',status='PASS',detail='TCP connection succeeded',error_code=None,http_status=None)
    claim = StructuredDiagnosis(summary='Local proxy TCP connection failed.',diagnosis_stage='connection.proxy.tcp',evidence_ids=(proof.id,),possible_causes=('TCP connection refused.',),recommended_actions=('Check whether proxy is listening.',),confidence='high',verdict='fault')
    try:
        validate_diagnosis_against_evidence(claim,(proof,))
    except DiagnosisValidationError:
        return
    print('ACTUAL validator accepted explicit failed TCP conclusion against same-stage PASS only:',claim.to_dict(),proof.to_dict())
    pytest.fail('contradictory factual failure was accepted')


from dataclasses import replace

def _proof(id, status):
    return DiagnosticEvidence(id=id, category=id.split('.')[0], name=id,
        status=status, detail='fixture', error_code=None, http_status=None)

def _claim(stage, ids, verdict='fault', confidence='high'):
    return StructuredDiagnosis('Fixture diagnosis',stage,tuple(ids),(),(),confidence,verdict)

@pytest.mark.parametrize('status', ['PASS','SKIP'])
def test_fault_requires_same_stage_fail(status):
    a = _proof('connection.proxy.tcp',status)
    b = _proof('connection.ssh.config','FAIL')
    with pytest.raises(DiagnosisValidationError,match='same stage'):
        validate_diagnosis_against_evidence(_claim('connection.proxy.tcp',(a.id,b.id)),(a,b))

def test_exact_failure_supports_fault_with_unrelated_healthy_evidence():
    a = _proof('connection.proxy.tcp','FAIL')
    b = _proof('connection.ssh.config','PASS')
    validate_diagnosis_against_evidence(_claim(a.id,(a.id,b.id)),(a,b))

@pytest.mark.parametrize('status',['FAIL','SKIP'])
def test_healthy_rejects_uncited_relevant_negative_or_skipped_evidence(status):
    a = _proof('connection.proxy.tcp','PASS')
    b = _proof('connection.proxy.handshake',status)
    with pytest.raises(DiagnosisValidationError,match='healthy verdict'):
        validate_diagnosis_against_evidence(_claim('connection.proxy',(a.id,), 'healthy'),(a,b))

def test_healthy_can_be_scoped_to_a_pass_check_not_the_whole_connection():
    a = _proof('connection.proxy.tcp','PASS')
    b = _proof('connection.ssh.config','FAIL')
    validate_diagnosis_against_evidence(_claim(a.id,(a.id,),'healthy'),(a,b))

def test_fault_cannot_reference_uncited_fail_as_support():
    a = _proof('connection.proxy.tcp','PASS')
    b = _proof('connection.proxy.handshake','FAIL')
    with pytest.raises(DiagnosisValidationError,match='same stage'):
        validate_diagnosis_against_evidence(_claim('connection.proxy',(a.id,)),(a,b))

def test_unknown_is_low_confidence_unknown_stage():
    a = _proof('connection.proxy.tcp','SKIP')
    claim = _claim('unknown',(a.id,),'unknown','low')
    validate_diagnosis_against_evidence(claim,(a,))
    for malformed in (replace(claim, confidence='high'), replace(claim, diagnosis_stage=a.id)):
        with pytest.raises(DiagnosisValidationError,match='unknown verdict'):
            validate_diagnosis_against_evidence(malformed,(a,))

def test_legacy_unlabelled_claim_fails_closed():
    a = _proof('connection.proxy.tcp','FAIL')
    with pytest.raises(DiagnosisValidationError,match='explicit verdict'):
        validate_diagnosis_against_evidence(replace(_claim(a.id,(a.id,)), verdict=None),(a,))

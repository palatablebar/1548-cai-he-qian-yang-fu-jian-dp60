"""端到端：纸况/墨路换代后按可比业务条件重出复核候选。"""
from proofswatch.pipeline import execute, open_fixture, preview
from proofswatch.swatch_rescan.contracts import EVIDENCE_GAP_REASON


def test_preset_run_carries_condition_ledger_and_stamp():
    report = preview()
    ledger = report['evidence_ledger']
    assert report['evidence_stamp'] == ledger['fingerprint']
    # 台账只由封窗成熟证据构成，缺测样本被显式登记而不是静默丢弃。
    assert {item['单号'] for item in ledger['omitted']} >= {'PS-1134', 'PS-1151', 'PS-1236'}
    assert all(set(item) >= {'作业区', '纸况档', '墨路档', '阳性证据', '阴性证据', '双类支撑'}
               for item in ledger['cells'])
    # 每条当班票都能查到本班采用的历史证据。
    assert len(ledger['gates']) == len(report['rows'])


def test_unknown_cohort_is_manual_review_never_zero_risk_release():
    report = preview()
    stray = next(row for row in report['rows'] if row['zone'] == '临时接管区')
    assert stray['state'] == '人工判读'
    assert stray['reason'] == EVIDENCE_GAP_REASON
    assert stray['条件证据']['双类支撑'] == '不足'
    # 转人工的票不占用工位，额度仍然守恒可查。
    assert stray['cost'] >= 1
    used = sum(row['cost'] for row in report['rows'] if row['state'] == '已分派')
    assert used + report['metrics'][-1]['value'] == report['capacity']


def test_same_input_recompute_keeps_risk_and_workstation_conclusion():
    fixture = open_fixture()
    first = execute(fixture['records'], 9, 'focus', as_of=fixture['as_of'])
    second = execute(list(reversed(fixture['records'])), 9, 'focus', as_of=fixture['as_of'])
    assert first['run_id'] == second['run_id']
    assert first['rows'] == second['rows']
    assert first['evidence_stamp'] == second['evidence_stamp']
    assert first['evidence_ledger'] == second['evidence_ledger']


def test_live_label_arriving_after_freeze_cannot_enter_evidence():
    fixture = open_fixture()
    entries = [dict(row) for row in fixture['records']]
    contact = next(row for row in entries if row['day'] == 88)
    contact['result_day'] = 94
    contact['outcome'] = 1
    before = preview()
    after = execute(entries)
    # 封窗后才确认的当班实绩不改变特征、模型、证据台账与处置结论。
    assert after['evidence_stamp'] == before['evidence_stamp']
    assert after['rows'] == before['rows']


def test_capacity_change_preserves_evidence_but_moves_workstation_use():
    tight = preview(3, 'balanced')
    wide = preview(30, 'focus')
    # 证据裁决只取决于业务条件和成熟历史，与工位额度无关。
    assert tight['evidence_stamp'] == wide['evidence_stamp']
    assert tight['evidence_ledger']['gates'] == wide['evidence_ledger']['gates']
    # 工位占用随额度对应变化，且结余可在工作台核对。
    def used(report):
        return sum(row['cost'] for row in report['rows'] if row['state'] == '已分派')
    assert used(wide) >= used(tight)
    assert used(wide) + wide['metrics'][-1]['value'] == wide['capacity']


def test_each_row_exposes_adopted_positive_and_negative_evidence():
    report = preview()
    for row in report['rows']:
        gate = row['条件证据']
        assert gate is not None and gate['裁决层级'] in {
            'EXACT_CONDITION', 'NEAR_CONDITION', 'SINGLE_CLASS_CELL',
            'NO_COHORT_HISTORY', 'CONDITION_NOT_MEASURED'}
        if gate['双类支撑'] == '齐备':
            assert gate['阳性证据单号'] != '—' and gate['阴性证据单号'] != '—'

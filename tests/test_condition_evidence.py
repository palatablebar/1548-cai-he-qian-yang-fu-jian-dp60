from dataclasses import replace
import pytest

from proofswatch.condition_evidence.contracts import CellEvidence, ConditionBands, EvidenceLedger, CohortRouting
from proofswatch.condition_evidence.service import (
    OMIT_IMMATURE, OMIT_UNMEASURED, build_evidence_ledger, gate_live_vector,
    ledger_evidence, tertile_cuts,
)
from proofswatch.pigment_context.contracts import FeatureVector


def vector(key, cohort='甲区', day=10, *, moisture=60.0, ink_c=25.0,
           outcome=0.0, observed=True, missing=()):
    # input_values 与 print_tickets.FIELDS 同序；条件轴固定在第 3、4 位。
    return FeatureVector(
        key=key, cohort=cohort, day=day,
        values=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6),
        factors=(1.0, 2.0, 3.0, 4.0, 5.0),
        missing=tuple(missing), excursions=(),
        outcome=outcome, observed=observed,
        input_values=(5.0, 6.0, 70.0, moisture, ink_c, 12.0),
    )


def history_grid(prefix='h', cohort='甲区'):
    """纸况、墨路各三档，每格放一阴一阳，形成完整双类支撑网格。"""

    moistures = (50.0, 62.0, 85.0)
    inks = (20.0, 28.0, 38.0)
    rows = []
    serial = 0
    for moisture in moistures:
        for ink_c in inks:
            for outcome in (0.0, 1.0):
                serial += 1
                rows.append(vector(f'{prefix}-{serial}', cohort, day=serial,
                                   moisture=moisture, ink_c=ink_c, outcome=outcome))
    return rows


def test_tertile_cuts_split_into_three_bands():
    cuts = tertile_cuts(list(range(9)))
    assert cuts[0] == pytest.approx(8 / 3) and cuts[1] == pytest.approx(16 / 3)
    band = ConditionBands('moisture', cuts, 9)
    assert [band.band_of(value) for value in (0, 2, 3, 5, 8)] == [0, 0, 1, 1, 2]


def test_tertile_cuts_tolerate_repeated_and_tiny_samples():
    cuts = tertile_cuts([7.0, 7.0, 7.0])
    assert cuts[0] < cuts[1]
    small = tertile_cuts([1.0, 2.0])
    assert small[0] < small[1]
    band = ConditionBands('ink_c', small, 2)
    # 退化分档仍给出确定、单调的档位归属。
    assert 0 <= band.band_of(1.0) <= 2 and 0 <= band.band_of(2.0) <= 2
    assert band.band_of(1.0) <= band.band_of(2.0)


def test_ledger_uses_only_confirmed_mature_history():
    # 封窗时尚未确认实绩的样本不能事后补进训练证据。
    unconfirmed = vector('open-1', outcome=None, observed=True, moisture=50, ink_c=20)
    censored = vector('open-2', outcome=1.0, observed=False, moisture=50, ink_c=20)
    live = [vector('live-1', day=90, moisture=50, ink_c=20)]
    ledger = build_evidence_ledger(tuple(history_grid()) + (unconfirmed, censored), live)
    keys = {key for cell in ledger.routings[0].cells for key in cell.positive_keys + cell.negative_keys}
    assert {'open-1', 'open-2'}.isdisjoint(keys)
    assert dict(ledger.omitted)['open-1'] == OMIT_IMMATURE
    assert dict(ledger.omitted)['open-2'] == OMIT_IMMATURE


def test_missing_condition_axis_is_omitted_not_silently_imputed():
    broken = vector('gap-1', moisture=60, ink_c=25, missing=('ink_c',))
    ledger = build_evidence_ledger(tuple(history_grid()) + (broken,),
                                   [vector('live-1', day=90)])
    assert dict(ledger.omitted)['gap-1'] == OMIT_UNMEASURED


def test_supported_cell_allows_release_and_records_both_classes():
    live = vector('live-1', day=90, moisture=50, ink_c=20)
    ledger = build_evidence_ledger(tuple(history_grid()), [live])
    supported, reason, cell, level = gate_live_vector(ledger, live)
    assert supported and reason == 'EVIDENCE_SUPPORTED' and level == 'EXACT_CONDITION'
    assert cell.positive >= 1 and cell.negative >= 1


def test_single_class_cell_forces_manual_review_even_at_zero_risk():
    # 作业区某条件格只有阴性证据：少数阳性异常失去证据，不得用全零风险放行。
    history = [vector('n1', '乙区', moisture=50, ink_c=20, outcome=0.0),
               vector('n2', '乙区', moisture=50, ink_c=20, outcome=0.0)]
    live = vector('live-neg', '乙区', day=90, moisture=50, ink_c=20)
    ledger = build_evidence_ledger(tuple(history), [live])
    supported, reason, cell, level = gate_live_vector(ledger, live)
    assert not supported and reason == 'SINGLE_CLASS_SUPPORT'
    assert cell.positive == 0 and cell.negative == 2


def test_unknown_cohort_without_any_history_is_gated():
    ledger = build_evidence_ledger(tuple(history_grid()),
                                   [vector('stray', '新接管区', day=90)])
    supported, reason, cell, level = gate_live_vector(
        ledger, vector('stray', '新接管区', day=90))
    assert not supported and reason == 'NO_COHORT_SUPPORT' and cell is None


def test_fallback_stays_inside_same_cohort_and_keeps_two_classes():
    # 乙区只在 (0,0) 格有双类证据；落在 (2,2) 格的当班票按条件距离回退，
    # 但绝不能借用甲区的证据。
    zone_b = [vector('b-neg', '乙区', moisture=50, ink_c=20, outcome=0.0),
              vector('b-pos', '乙区', moisture=50, ink_c=20, outcome=1.0)]
    live = vector('b-live', '乙区', day=90, moisture=90, ink_c=40)
    ledger = build_evidence_ledger(tuple(history_grid()) + tuple(zone_b), [live])
    supported, reason, cell, level = gate_live_vector(ledger, live)
    assert supported and level == 'NEAR_CONDITION'
    assert set(cell.positive_keys + cell.negative_keys) == {'b-neg', 'b-pos'}


def test_live_vector_with_missing_condition_cannot_be_released():
    ledger = build_evidence_ledger(tuple(history_grid()),
                                   [vector('live-x', day=90, missing=('moisture',))])
    supported, reason, _, level = gate_live_vector(
        ledger, vector('live-x', day=90, missing=('moisture',)))
    assert not supported and reason == 'CONDITION_NOT_MEASURED' and level == 'CONDITION_NOT_MEASURED'


def test_ledger_rebuild_is_order_invariant():
    history = tuple(history_grid())
    live = [vector('live-1', day=90, moisture=62, ink_c=28)]
    first = build_evidence_ledger(history, live)
    second = build_evidence_ledger(tuple(reversed(history)), list(reversed(live)))
    assert first.fingerprint() == second.fingerprint()
    assert ledger_evidence(first, []) == ledger_evidence(second, [])


def test_fingerprint_changes_when_evidence_set_changes():
    history = tuple(history_grid())
    live = [vector('live-1', day=90)]
    base = build_evidence_ledger(history, live).fingerprint()
    swapped = build_evidence_ledger((replace(history[0], outcome=1.0), *history[1:]), live).fingerprint()
    assert base != swapped


def test_workbench_rows_list_every_adopted_evidence_key():
    live = vector('live-1', day=90, moisture=50, ink_c=20)
    ledger = build_evidence_ledger(tuple(history_grid()), [live])
    _, _, cell, _ = gate_live_vector(ledger, live)
    rows = ledger_evidence(ledger, [{'cohort': '甲区', 'signature': (0, 0)}])
    target = next(row for row in rows if row['作业区'] == '甲区'
                  and row['纸况档'] == 0 and row['墨路档'] == 0)
    assert target['双类支撑'] == '齐备' and target['当班命中单数'] == 1
    assert set(cell.positive_keys).issubset(set(target['阳性单号'].split('、')))
    assert set(cell.negative_keys).issubset(set(target['阴性单号'].split('、')))


def test_evidence_ledger_is_content_addressable_with_cells():
    routing = CohortRouting('甲区', (CellEvidence('甲区', (0, 0), ('p1',), ('n1',)),))
    bands = (ConditionBands('moisture', (60.0, 75.0), 9),
             ConditionBands('ink_c', (26.0, 33.0), 9))
    ledger = EvidenceLedger(bands, (routing,), ())
    assert isinstance(ledger.fingerprint(), str) and len(ledger.fingerprint()) == 16

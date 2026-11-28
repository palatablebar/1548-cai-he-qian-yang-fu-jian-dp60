from collections import defaultdict
from statistics import quantiles

from .contracts import BAND_COUNT, CONDITION_FIELDS, CellEvidence, ConditionBands, CohortRouting, EvidenceLedger

# 封窗后才允许进入证据台账：只有已确认二元实绩、且纸况墨路两项量测齐备的成熟
# 历史样本才有资格。当班未确认实绩（observed 为假或缺 outcome）一律不得入选，
# 缺任一条件轴量测的样本也无法与当班业务条件比对，登记为剔除而不是静默丢弃。
OMIT_IMMATURE = 'NOT_CONFIRMED_AT_FREEZE'
OMIT_UNMEASURED = 'CONDITION_NOT_MEASURED'


def tertile_cuts(values):
    """秩次三分位切点；对重复值和小样本保持稳健、切点严格递增。

    样本不足三档时退化为按中位数切分，并把第二个切点放在观测最大值上，
    保证三档结构稳定、可复算，而不是因 statistics.quantiles 的 n>样本数限制报错。
    """

    ordered = sorted(values)
    if not ordered:
        raise ValueError('成熟业务条件量测不足，无法分档')
    if len(ordered) < BAND_COUNT:
        midpoint = ordered[len(ordered) // 2]
        ceiling = ordered[-1]
        low = min(ordered)
        first = midpoint if midpoint > low else low
        second = ceiling if ceiling > first else first + 1.0
        return float(first), float(second)
    cuts = quantiles(ordered, n=BAND_COUNT, method='inclusive')
    first, second = (float(cut) for cut in cuts[:BAND_COUNT - 1])
    if second <= first:
        # 大量重复值导致切点重合：在重合点之上抬升一个最小步长，维持有序分档。
        second = first + 1.0
    return first, second


def freeze_bands(history):
    bands = []
    for field in CONDITION_FIELDS:
        slot = _field_slot(field)
        series = [vector.input_values[slot] for vector in history]
        bands.append(ConditionBands(field, tertile_cuts(series), len(series)))
    return tuple(bands)


def _field_slot(field):
    # FeatureVector.input_values 与 print_tickets.FIELDS 同序：
    # cyan, magenta, register, moisture, ink_c, image_blocks
    return 3 if field == 'moisture' else 4


def build_evidence_ledger(history, live):
    """按可比业务条件裁决每个作业区可采用的历史证据。

    history 为已封窗的成熟特征向量（拟合/校准/回放三段），live 仅用于枚举当班
    出现的作业区与条件格；当班样本本身绝不进入证据台账。
    """

    accepted = []
    omitted = []
    for vector in sorted(history, key=lambda item: (item.day, item.key)):
        if not vector.observed or vector.outcome not in (0, 1):
            omitted.append((vector.key, OMIT_IMMATURE))
            continue
        # transform 阶段会用拟合中位数补值，但补值样本不能当作可比条件证据；
        # 以特征向量保留的原始缺测字段为准，而不是补后的 input_values。
        if set(CONDITION_FIELDS) & set(vector.missing):
            omitted.append((vector.key, OMIT_UNMEASURED))
            continue
        accepted.append(vector)
    if not accepted:
        raise ValueError('封窗台账缺少可比业务条件的成熟证据')

    bands = freeze_bands(accepted)
    moisture_band, ink_band = bands

    grouped = defaultdict(lambda: defaultdict(lambda: ([], [])))
    for vector in accepted:
        signature = (moisture_band.band_of(vector.input_values[3]),
                     ink_band.band_of(vector.input_values[4]))
        positive, negative = grouped[vector.cohort][signature]
        (positive if vector.outcome == 1 else negative).append(vector.key)

    live_cohorts = tuple(sorted({vector.cohort for vector in live}))
    live_signatures = defaultdict(set)
    for vector in live:
        live_signatures[vector.cohort].add(
            (moisture_band.band_of(vector.input_values[3]),
             ink_band.band_of(vector.input_values[4])))

    routings = []
    for cohort in live_cohorts:
        cells = []
        signatures = set(grouped[cohort]) | live_signatures[cohort]
        for signature in sorted(signatures):
            positive, negative = grouped[cohort].get(signature, ([], []))
            cells.append(CellEvidence(cohort, signature,
                                      tuple(sorted(positive)), tuple(sorted(negative))))
        routings.append(CohortRouting(cohort, tuple(cells)))

    return EvidenceLedger(bands, tuple(routings),
                          tuple(sorted(omitted, key=lambda item: item[0])))


def gate_live_vector(ledger, vector):
    """当班单张色样票的证据裁决。

    返回 (可否放行, 原因码, 命中证据格或 None, 回退层级)。任一作业区在对应业务
    条件上失去正负任一类支撑即转人工，调用方不得以全零风险直接放行。当班票自身
    纸况或墨路缺测时，业务条件不可比，同样不得放行。
    """

    if set(CONDITION_FIELDS) & set(vector.missing):
        return False, 'CONDITION_NOT_MEASURED', None, 'CONDITION_NOT_MEASURED'
    signature = ledger.signature_for(vector.input_values[3], vector.input_values[4])
    cell, level = ledger.resolve(vector.cohort, signature)
    if cell is None:
        return False, 'NO_COHORT_SUPPORT', None, level
    if not cell.supported:
        return False, 'SINGLE_CLASS_SUPPORT', cell, level
    return True, 'EVIDENCE_SUPPORTED', cell, level


def ledger_evidence(ledger, gate_results):
    """工作台证据视图：本班每个作业区采用了哪些历史证据、剩余工位由派单环节补充。"""

    rows = []
    for routing in ledger.routings:
        covered = [item for item in gate_results if item['cohort'] == routing.cohort]
        for cell in routing.cells:
            rows.append({
                '作业区': cell.cohort,
                '纸况档': cell.signature[0],
                '墨路档': cell.signature[1],
                '阳性证据': cell.positive,
                '阴性证据': cell.negative,
                '阳性单号': '、'.join(cell.positive_keys) or '—',
                '阴性单号': '、'.join(cell.negative_keys) or '—',
                '双类支撑': '齐备' if cell.supported else '不足',
                '当班命中单数': sum(1 for item in covered if item['signature'] == cell.signature),
            })
    return sorted(rows, key=lambda row: (row['作业区'], row['纸况档'], row['墨路档']))


def band_evidence(ledger):
    names = dict(zip(CONDITION_FIELDS, ('纸况含水率', '墨路墨温'), strict=True))
    return [{'条件轴': names[band.field], '字段': band.field,
             '分位切点': tuple(round(cut, 3) for cut in band.cuts),
             '成熟量测数': band.populated} for band in ledger.bands]


def omitted_evidence(ledger):
    return [{'单号': key, '剔除原因': reason} for key, reason in ledger.omitted]

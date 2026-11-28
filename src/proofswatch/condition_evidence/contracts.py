from dataclasses import dataclass
from hashlib import sha256
import json


def _canonical(content):
    return json.dumps(content, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


# 业务条件轴：纸况（含水率 0.1%）与墨路（墨温 ℃）。
# 换代后当班样本按这两个可比条件回查历史证据，避免把旧批分布偏差整体带进当班。
CONDITION_FIELDS = ('moisture', 'ink_c')
BAND_COUNT = 3
# 每个作业区在命中的业务条件格内，至少各保留一条已确认阳性与阴性证据。
MIN_CLASS_SUPPORT = 1


@dataclass(frozen=True, slots=True)
class ConditionBands:
    """成熟历史冻结下来的条件分位边界（每条轴 BAND_COUNT 档，含两个切点）。"""

    field: str
    cuts: tuple[float, ...]
    populated: int

    def __post_init__(self):
        if self.field not in CONDITION_FIELDS:
            raise ValueError('业务条件轴未登记')
        if len(self.cuts) != BAND_COUNT - 1 or self.cuts[0] >= self.cuts[1]:
            raise ValueError('条件分位切点必须递增')
        if self.populated <= 0:
            raise ValueError('条件分档缺少成熟量测')

    def band_of(self, value):
        for index, cut in enumerate(self.cuts):
            if value <= cut:
                return index
        return BAND_COUNT - 1


@dataclass(frozen=True, slots=True)
class CellEvidence:
    """作业区 × 业务条件格内已封窗确认的历史证据。"""

    cohort: str
    signature: tuple[int, int]
    positive_keys: tuple[str, ...]
    negative_keys: tuple[str, ...]

    @property
    def positive(self):
        return len(self.positive_keys)

    @property
    def negative(self):
        return len(self.negative_keys)

    @property
    def supported(self):
        return self.positive >= MIN_CLASS_SUPPORT and self.negative >= MIN_CLASS_SUPPORT


@dataclass(frozen=True, slots=True)
class CohortRouting:
    """单个作业区的证据裁决：当班每个条件格采用了哪些历史证据、是否双类齐备。"""

    cohort: str
    cells: tuple[CellEvidence, ...]

    def cell(self, signature):
        for cell in self.cells:
            if cell.signature == signature:
                return cell
        return None


@dataclass(frozen=True, slots=True)
class EvidenceLedger:
    """封窗时点的完整证据台账，随每次复算确定性重建。"""

    bands: tuple[ConditionBands, ...]
    routings: tuple[CohortRouting, ...]
    omitted: tuple[tuple[str, str], ...]

    def signature_for(self, moisture, ink_c):
        table = {band.field: band for band in self.bands}
        return table['moisture'].band_of(moisture), table['ink_c'].band_of(ink_c)

    def routing(self, cohort):
        for item in self.routings:
            if item.cohort == cohort:
                return item
        return None

    def resolve(self, cohort, signature):
        """返回 (证据格, 回退层级)；无任何同作业区证据时返回 (None, 层级)。

        裁决优先级：
        - 精确条件格双类齐备 → 直接采用（EXACT_CONDITION）。
        - 精确条件格存在但只有单类 → 该作业区在当前可比条件下确实丢失了另一类
          证据（旧批已确认真异常无法对号），不允许回退掩盖，转人工（SINGLE_CLASS_CELL）。
        - 精确条件格完全无证据（空格）→ 才允许在同一作业区内按业务条件距离回退
          到最近的双类格（NEAR_CONDITION），绝不跨作业区拼凑。
        """

        routing = self.routing(cohort)
        if routing is None:
            return None, 'NO_COHORT_HISTORY'
        exact = routing.cell(signature)
        if exact is not None and exact.supported:
            return exact, 'EXACT_CONDITION'
        if exact is not None and (exact.positive or exact.negative):
            # 精确格有证据但单类：保留该格证据供人工核对，禁止近邻回退。
            return exact, 'SINGLE_CLASS_CELL'
        fallback = sorted(
            (cell for cell in routing.cells if cell.supported),
            key=lambda cell: (manhattan(cell.signature, signature), cell.signature),
        )
        if fallback:
            return fallback[0], 'NEAR_CONDITION'
        return None, 'NO_COHORT_HISTORY'

    def fingerprint(self):
        """内容指纹：边界、每格证据单号与剔除清单共同决定，输入顺序不影响结果。"""

        payload = [
            [(band.field, band.cuts, band.populated) for band in self.bands],
            [(routing.cohort,
              [(cell.signature, cell.positive_keys, cell.negative_keys) for cell in routing.cells])
             for routing in self.routings],
            self.omitted,
        ]
        return sha256(_canonical(payload).encode()).hexdigest()[:16]


def manhattan(left, right):
    return abs(left[0] - right[0]) + abs(left[1] - right[1])

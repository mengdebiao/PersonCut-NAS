"""Camera target groups for the bundled COCO-trained YOLOX models."""

from typing import Literal

Target = Literal['person', 'vehicle', 'animal', 'baby_cry']
VISUAL_TARGETS = ('person', 'vehicle', 'animal')
TARGETS = (*VISUAL_TARGETS, 'baby_cry')
CLASS_GROUPS = {
    'person': (0,),
    'vehicle': tuple(range(1, 9)),
    'animal': tuple(range(14, 24)),
}
CLASS_TARGET = {class_id: target for target, ids in CLASS_GROUPS.items() for class_id in ids}


def normalize_targets(values):
    if not isinstance(values, (list, tuple)) or not values or any(value not in TARGETS for value in values):
        raise ValueError('请至少选择一种识别目标：人物、交通工具、动物或婴儿哭声')
    return [target for target in TARGETS if target in values]

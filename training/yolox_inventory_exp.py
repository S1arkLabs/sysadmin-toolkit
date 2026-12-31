"""YOLOX experiment settings. Upstream YOLOX is installed separately."""
import os
from yolox.exp import Exp as BaseExp


class Exp(BaseExp):
    def __init__(self):
        super().__init__()
        self.exp_name = "s1ark-inventory"
        self.depth, self.width = .33, .375
        self.input_size = self.test_size = (416, 416)
        self.mosaic_scale = (.5, 1.5)
        self.enable_mixup = False
        self.num_classes = int(os.environ["INVENTORY_NUM_CLASSES"])
        self.data_dir = os.environ["INVENTORY_DATASET"]
        self.output_dir = os.environ["INVENTORY_TRAIN_OUTPUT"]
        self.max_epoch = int(os.environ.get("INVENTORY_EPOCHS", "50"))
        self.warmup_epochs = min(5, max(1, self.max_epoch // 10))
        self.no_aug_epochs = min(5, max(1, self.max_epoch // 10))
        self.data_num_workers = 2
        self.eval_interval = 1
        self.seed = 42

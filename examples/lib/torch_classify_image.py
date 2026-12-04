# PyTorch names what is in a picture (MobileNetV3, trained on 1000 kinds of things; about 10 MB download once).
# Uses ~/drowsiness_lab/room.jpg, or change PATH. It only knows its 1000 classes, so a room gives odd guesses.
import torch, torchvision
from torchvision.io import read_image

PATH = "/root/drowsiness_lab/room.jpg"
weights = torchvision.models.MobileNet_V3_Small_Weights.DEFAULT
model = torchvision.models.mobilenet_v3_small(weights=weights).eval()
prep = weights.transforms()
img = read_image(PATH)
with torch.no_grad():
    p = model(prep(img).unsqueeze(0)).softmax(1)[0]
for v, i in zip(*p.topk(5)):
    print("%5.1f%%  %s" % (100 * v.item(), weights.meta["categories"][i]))

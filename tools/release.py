import shutil
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from publish import parse_post

PACIFIC = ZoneInfo("America/Los_Angeles")
RELEASE_TIME = time(6, 0)


@dataclass(frozen=True)
class Released:
    released: tuple
    unchanged: tuple
    held: tuple
    images: tuple


def release(queue_root, blog_root, now, backfill=False):
    queue, blog = Path(queue_root), Path(blog_root)
    if now.astimezone(PACIFIC).time() < RELEASE_TIME:
        return Released(released=(), unchanged=(), held=(), images=())
    posts, images = [], []
    for path in sorted((queue / "posts").glob("*.txt")):
        post = parse_post(path.read_bytes(), f"queue/posts/{path.name}")
        shutil.copyfile(path, blog / "posts" / path.name)
        shutil.copyfile(queue / "img" / post.image, blog / "notes" / "img" / post.image)
        posts.append(f"posts/{path.name}")
        images.append(post.image)
    return Released(released=tuple(posts), unchanged=(), held=(), images=tuple(images))

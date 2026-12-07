WROTE = "wrote "


def written_paths(wrote_lines):
    return [line.removeprefix(WROTE) for line in wrote_lines if line.startswith(WROTE)]

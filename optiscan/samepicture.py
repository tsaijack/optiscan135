"""Changes of what develops a frame that changed no picture: {the stamp of the sources after it: the stamp before it}, as develop.code()
makes them. What was kept of a developed frame (the dust repairs, the pictures of the Rolls page) is then still right, and is not
made again. Outside optiscan/picture, since the files in there that develop are part of the stamp. A stamp is of the very bytes of the sources, so
any later change has one of its own and is not in here. An entry only after a comparison bit for bit, of
frames developed as Natural too from the next change on (natural.py is one of the sources). Local addition (Film-scanner)."""

SAME = {
    # 2026-12-25, only the files that develop count from here on (develop._sources); none of them but develop.code itself is another. The
    # stamp before is the one kept through the quicker ways of threads.by_parts, negative.binned and develop.sampled of the same day, whose
    # numbers, small pictures, crops, whole frames and JPEG, TIFF and DNG files of four strips were the same bit for bit; tests/test_parts.py
    "8cd0bac3338e": "637f10b13f01",
    # 2026-12-26, upstream's 0.3.1 merged (develop.save_jpeg writes a file Pillow has no room for once more, threads.in_order takes fewer
    # blocks while memory is short): 20 frames of four strips, half of them as if memory were short, and their JPEG files the same bit for
    # bit but for the time in the colour profile
    "1d07d11bd9cd": "637f10b13f01",
    # 2026-12-26, the setting "colour_noise" in chain.py: nothing that develops reads it (chroma.py works on the finished frame, after
    # develop). The numbers, small pictures, densities, crops and whole frames of 9 frames of three strips (as saved; one of each strip also
    # corrected, with the detail controls, as a slide and as black and white) the same bit for bit
    "146665edc6dd": "637f10b13f01",
    # 2026-12-26, the Natural develop beside Classic (natural.py, and where develop.py and chain.py go to it): what is developed as Classic is
    # the same. Every frame of three strips opened from the pass and again from what was kept (numbers, densities, small pictures, crops,
    # the names things are kept under), and 30 whole frames (as saved; corrected; with the detail controls; as black and white; as a slide)
    # the same bit for bit
    "6cd604b0b065": "637f10b13f01",
    # 2026-12-26, natural.py: "from" of the neutral axis never above "to", and the place of an anchor without any grey. Classic against the
    # sources before Natural and Natural against those of the entry above, each every frame of three strips and 30 whole frames as there: the same bit
    # for bit. (A crop with "colour_noise" on Natural is another: chroma.film of the same day, which is no part of the stamp)
    "73f6e6fb09c4": "637f10b13f01",
}

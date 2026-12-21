"""H.264 output options for broadcast MP4 files."""


def disa_mp4_args(codec: str) -> list[str]:
    """Include SPS/PPS at keyframes and an AUD before each access unit.

    DISA showed no scan type for 18635 when SPS/PPS were only in avcC.
    During direct libx264 encoding the extradata is still Annex B, so
    dump_extra can prepend it before the MP4 muxer converts the packets.
    MPEG-TS intermediates already carry these headers.
    """
    if codec != "libx264":
        return []
    return ["-bsf:v", "dump_extra=freq=keyframe,h264_metadata=aud=insert"]

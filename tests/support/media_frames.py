"""Generic decoded-frame lookup used by narration regression tests."""

def frame_at(container,seconds):
    stream=container.streams.video[0]
    container.seek(int(seconds/stream.time_base),stream=stream,backward=True)
    for frame in container.decode(stream):
        if float(frame.pts*frame.time_base)>=seconds-.015:
            return frame.to_ndarray(format='rgb24')
    raise ValueError('Seek produced no frame')


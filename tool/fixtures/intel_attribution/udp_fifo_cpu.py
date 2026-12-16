"""CPU limits for the opt-in Darwin FIFO experiment, shared by replay and CSV checks."""
import math


def fifo_cpu(samples, step, seconds):
    """Return a receipt and independent failures for one sampling clock.

    The producer samples on a fixed grid. Adjacent reads jitter around the
    requested step, so excluding every duration just below it would bias p99.
    Only an extra short terminal fragment can fall outside the population.
    Raw peaks and the runaway check include every sample, even that fragment.
    """
    if step not in (1, 5) or seconds not in (180, 3600):
        raise ValueError("invalid FIFO CPU clock")
    values = list(samples)
    if not values or not all(type(v) in (int, float) and math.isfinite(v) and v >= 0
                             for sample in values for v in sample):
        raise ValueError("invalid FIFO CPU sample")
    issues = []
    full, elapsed = [], 0.
    floor = .5 if step == 1 else 4.
    for i, (dt, cpu) in enumerate(values, 1):
        elapsed += dt
        if dt <= 0 or dt > step + .5 or (i < len(values) and
                (dt < floor or not i*step - 1e-6 <= elapsed <= i*step + .5 + 1e-6)):
            issues.append(f'invalid {step}s CPU clock at {i}')
        if dt >= floor:
            full.append(cpu)
    if len(full) < seconds // step or elapsed < seconds - .1:
        issues.append(f'incomplete {step}s CPU clock')
    # Nearest rank is one-based. Exactly 50% is outside the target.
    p99 = sorted(full)[(99*len(full) - 1)//100] if full else None
    if p99 is not None and p99 >= 50:
        issues.append(f'{step}s CPU p99 limit')
    peak = max(cpu for _, cpu in values)
    if peak >= 300:
        issues.append(f'{step}s CPU runaway')
    return dict(full_windows=len(full), full_ge50=sum(cpu >= 50 for cpu in full),
                p99_pct=p99, raw_peak_pct=peak,
                tail_pct=values[-1][1] if values[-1][0] < floor else None), issues

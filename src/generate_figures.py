"""
Generate the README figures from the analytical database and the benchmark report.

All values are read at runtime from:
- data/processed/banking.duckdb (opened read-only)
- reports/benchmark.json

Figures are written as PNG files to docs/figures/. Run from the repository
root, after the pipeline and the benchmark:

    python src/generate_figures.py
"""

import json
from pathlib import Path

import duckdb
import matplotlib

matplotlib.use("Agg")  # file output only, no display window needed

import matplotlib.pyplot as plt  # noqa: E402  (must follow matplotlib.use)
from matplotlib.ticker import FuncFormatter  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "processed" / "banking.duckdb"
BENCHMARK_PATH = ROOT / "reports" / "benchmark.json"
FIGURE_DIR = ROOT / "docs" / "figures"

DPI = 200

# One consistent palette: blue = DuckDB / primary measure, orange = pandas,
# red only for negative values. Text stays in neutral inks.
COLORS = {
    "primary": "#257de0",
    "secondary": "#f47230",
    "negative": "#ec4647",
    "text": "#191919",
    "muted": "#666666",
    "grid": "#e6e6e6",
}

SEGMENT_ORDER = ["Retail", "Affluent", "Private Banking", "Unknown"]

BENCHMARK_LABELS = {
    "aggregation": "Simple aggregation",
    "join": "Join and aggregation",
    "monthly_analytics": "Complex monthly analytics",
}

# LTV bucket limits as defined in sql/portfolio_analysis.sql (Low <= 60%, Medium <= 80%).
LTV_BUCKET_LIMITS = (0.60, 0.80)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def apply_style():
    """A restrained, consistent style for all figures."""
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Segoe UI", "Arial", "DejaVu Sans"],
        "font.size": 10,
        "axes.titlesize": 11,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.labelcolor": COLORS["text"],
        "axes.edgecolor": "#bdbdbd",
        "axes.linewidth": 0.8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "axes.axisbelow": True,
        "grid.color": COLORS["grid"],
        "grid.linewidth": 0.8,
        "xtick.color": COLORS["muted"],
        "ytick.color": COLORS["muted"],
        "text.color": COLORS["text"],
        "legend.frameon": False,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
    })


def chf_millions(value, decimals=1):
    return f"CHF {value / 1e6:,.{decimals}f}m"


def add_footnote(fig, text):
    fig.text(0.01, -0.02, text, ha="left", va="top", fontsize=8, color=COLORS["muted"], wrap=True)


def save(fig, name):
    path = FIGURE_DIR / name
    fig.savefig(path, dpi=DPI, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"Saved: {path.relative_to(ROOT).as_posix()}")
    return path


def ordered_segments(df):
    """Known segments in business order; any unexpected segment is appended."""
    order = [s for s in SEGMENT_ORDER if s in set(df["segment"])]
    order += sorted(set(df["segment"]) - set(order))
    return df.set_index("segment").loc[order].reset_index()


def query(con, sql):
    return con.execute(sql).df()


# ---------------------------------------------------------------------------
# Data access (all analytical values come from these queries)
# ---------------------------------------------------------------------------

def load_benchmark():
    report = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    return report


def load_profitability(con):
    return query(con, """
        SELECT
            segment,
            COUNT(*) AS customers,
            CAST(SUM(contribution_margin) AS DOUBLE) AS total_contribution,
            CAST(AVG(contribution_margin) AS DOUBLE) AS avg_contribution,
            100.0 * COUNT(*) FILTER (WHERE contribution_margin < 0) / COUNT(*) AS pct_negative,
            CAST(ANY_VALUE(ftp_rate) AS DOUBLE) AS ftp_rate
        FROM mart.customer_profitability
        GROUP BY segment
    """)


def load_maturity_profile(con):
    return query(con, """
        SELECT
            maturity_bucket,
            COUNT(*) AS mortgages,
            CAST(SUM(outstanding_principal) AS DOUBLE) AS exposure,
            MIN(days_to_maturity) AS min_days,
            MIN(maturity_date - CAST(days_to_maturity AS INTEGER)) AS reference_date
        FROM mart.mortgage_portfolio
        GROUP BY maturity_bucket
        ORDER BY min_days
    """)


def load_ltv(con):
    loans = query(con, """
        SELECT
            CAST(ltv AS DOUBLE) AS ltv,
            CAST(outstanding_principal AS DOUBLE) AS exposure
        FROM mart.mortgage_portfolio
        WHERE ltv IS NOT NULL
    """)
    buckets = query(con, """
        SELECT
            ltv_bucket,
            COUNT(*) AS mortgages,
            CAST(SUM(outstanding_principal) AS DOUBLE) AS exposure,
            CAST(AVG(ltv) AS DOUBLE) AS avg_ltv
        FROM mart.mortgage_portfolio
        GROUP BY ltv_bucket
        ORDER BY avg_ltv
    """)
    return loans, buckets


def load_ftp_sensitivity(con):
    totals = query(con, """
        SELECT
            shock_bps,
            CAST(ANY_VALUE(scenario_ftp_rate) AS DOUBLE) AS scenario_ftp_rate,
            CAST(SUM(margin_change) AS DOUBLE) AS margin_change,
            CAST(SUM(scenario_margin) AS DOUBLE) AS scenario_margin
        FROM mart.ftp_sensitivity
        GROUP BY shock_bps
        ORDER BY shock_bps
    """)
    by_segment = query(con, """
        SELECT
            segment,
            CAST(margin_change AS DOUBLE) AS margin_change
        FROM mart.ftp_sensitivity
        WHERE shock_bps = (SELECT MAX(shock_bps) FROM mart.ftp_sensitivity)
    """)
    return totals, by_segment


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

def plot_benchmark(report):
    results = report["results"]
    labels = [BENCHMARK_LABELS.get(r["test"], r["test"]) for r in results]
    x = range(len(results))
    width = 0.36

    fig, ax = plt.subplots(figsize=(9, 5))
    for offset, engine, color, name in [(-width / 2, "duckdb", COLORS["primary"], "DuckDB"),
                                        (width / 2, "pandas", COLORS["secondary"], "pandas")]:
        medians = [r[f"{engine}_median_seconds"] * 1000 for r in results]
        lows = [m - min(r[f"{engine}_seconds"]) * 1000 for m, r in zip(medians, results)]
        highs = [max(r[f"{engine}_seconds"]) * 1000 - m for m, r in zip(medians, results)]
        positions = [i + offset for i in x]
        ax.bar(positions, medians, width, color=color, label=f"{name} (median)", zorder=2)
        ax.errorbar(positions, medians, yerr=[lows, highs], fmt="none", ecolor="#4d4d4d",
                    elinewidth=1, capsize=3, zorder=3)
        for pos, value, high in zip(positions, medians, highs):
            ax.text(pos, value + high + 4, f"{value:.1f} ms", ha="center", va="bottom", fontsize=9)

    tick_labels = []
    for label, r in zip(labels, results):
        speedup = r["duckdb_speedup"]
        verdict = f"DuckDB {speedup:.2f}x faster" if speedup >= 1 else f"pandas {1 / speedup:.2f}x faster"
        match = "results identical" if r["results_match"] else "RESULTS DIFFER"
        tick_labels.append(f"{label}\n{verdict}\n({match})")
    ax.set_xticks(list(x), tick_labels)
    ax.tick_params(axis="x", colors=COLORS["text"], length=0)
    ax.set_ylabel("Execution time (ms)")
    ax.set_ylim(0, max(max(r["pandas_seconds"] + r["duckdb_seconds"]) for r in results) * 1000 * 1.15)
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper left")
    ax.set_title("DuckDB vs pandas: median execution time per query")

    env = report["environment"]
    add_footnote(fig, (
        f"Median of {report['n_runs']} timed runs after one warm-up run; whiskers show min-max. "
        f"Both engines read the same Parquet files on every run. Speedup = pandas median / DuckDB median.\n"
        f"{env['platform']}, {env['cpu_count']} logical CPUs, Python {env['python']}, "
        f"DuckDB {env['duckdb']} ({env['duckdb_threads']} threads), pandas {env['pandas']}. "
        f"Execution time only; memory use was not measured."
    ))
    return save(fig, "benchmark_duckdb_vs_pandas.png")


def plot_profitability(df):
    df = ordered_segments(df)
    labels = [f"{s}\n({n:,} customers)" for s, n in zip(df["segment"], df["customers"])]
    y = list(range(len(df)))[::-1]  # first segment on top

    fig, axes = plt.subplots(1, 3, figsize=(13, 4.6), sharey=True)
    panels = [
        ("Total contribution", df["total_contribution"] / 1e6, lambda v: f"CHF {v:,.2f}m", "CHF million"),
        ("Average per customer", df["avg_contribution"], lambda v: f"CHF {v:,.0f}", "CHF per customer"),
        ("Customers with negative contribution", df["pct_negative"], lambda v: f"{v:.1f}%", "% of customers"),
    ]
    for ax, (title, values, fmt, xlabel) in zip(axes, panels):
        colors = [COLORS["negative"] if v < 0 else COLORS["primary"] for v in values]
        if title.startswith("Customers"):
            colors = [COLORS["primary"]] * len(values)
        ax.barh(y, values, height=0.6, color=colors, zorder=2)
        span = max(values.max(), 0) - min(values.min(), 0)
        for yi, v in zip(y, values):
            ax.text(v + (0.02 * span if v >= 0 else -0.02 * span), yi, fmt(v),
                    va="center", ha="left" if v >= 0 else "right", fontsize=9)
        ax.set_xlim(min(values.min(), 0) * 1.3, max(values.max(), 0) * 1.3)
        ax.axvline(0, color="#9e9e9e", linewidth=0.8)
        ax.set_title(title)
        ax.set_xlabel(xlabel)
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.tick_params(axis="y", length=0)
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(y, labels)
    axes[0].tick_params(axis="y", colors=COLORS["text"], length=0)

    total = df["total_contribution"].sum()
    fig.suptitle(f"Estimated annualized contribution margin by segment (total {chf_millions(total, 2)})",
                 x=0.01, ha="left", fontweight="bold", fontsize=12, y=1.03)
    ftp = df["ftp_rate"].iloc[0]
    add_footnote(fig, (
        f"Contribution = deposit margin + mortgage margin (both against a {ftp:.2%} FTP rate) + account, card and "
        f"investment fees - illustrative servicing costs. An estimate of contribution margin, not net profit. "
        f"'Unknown' = customers whose segment is missing in the source system."
    ))
    return save(fig, "profitability_by_segment.png")


def plot_maturity(df):
    reference_date = df["reference_date"].iloc[0]
    fig, ax = plt.subplots(figsize=(9, 4.8))
    x = range(len(df))
    ax.bar(x, df["exposure"] / 1e6, width=0.6, color=COLORS["primary"], zorder=2)
    share = df["exposure"] / df["exposure"].sum()
    for xi, exposure, n, s in zip(x, df["exposure"], df["mortgages"], share):
        ax.text(xi, exposure / 1e6 + df["exposure"].max() / 1e6 * 0.02,
                f"{chf_millions(exposure)}\n{s:.1%} | {n:,} loans", ha="center", va="bottom", fontsize=9)
    ax.set_xticks(list(x), df["maturity_bucket"])
    ax.tick_params(axis="x", colors=COLORS["text"], length=0)
    ax.set_ylim(0, df["exposure"].max() / 1e6 * 1.25)
    ax.set_ylabel("Outstanding principal (CHF million)")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.grid(axis="x", visible=False)
    ax.set_xlabel("Remaining time to maturity")
    ax.set_title(f"Mortgage exposure by remaining maturity (total {chf_millions(df['exposure'].sum())}, "
                 f"as of {reference_date:%Y-%m-%d})")
    add_footnote(fig, "Remaining maturity = maturity date minus reference date. Buckets as defined in "
                      "sql/portfolio_analysis.sql (1 year = 365 days).")
    return save(fig, "mortgage_maturity_profile.png")


def plot_ltv(loans, buckets):
    ltv_pct = loans["ltv"] * 100
    low, high = int(ltv_pct.min() // 2.5 * 2.5), int(-(-ltv_pct.max() // 2.5) * 2.5)
    bins = [low + 2.5 * i for i in range(int((high - low) / 2.5) + 1)]

    fig, ax = plt.subplots(figsize=(9, 4.8))
    counts, _, _ = ax.hist(ltv_pct, bins=bins, color=COLORS["primary"], edgecolor="white", linewidth=1.5, zorder=2)
    ax.set_ylim(0, counts.max() * 1.45)
    weighted = (loans["ltv"] * loans["exposure"]).sum() / loans["exposure"].sum() * 100
    ax.axvline(weighted, color=COLORS["text"], linestyle="--", linewidth=1.2, zorder=3)
    ax.text(weighted + 0.4, counts.max() * 1.08, f"Exposure-weighted\naverage LTV {weighted:.1f}%",
            ha="left", va="bottom", fontsize=9)
    for limit in LTV_BUCKET_LIMITS:
        if low <= limit * 100 <= high:
            ax.axvline(limit * 100, color=COLORS["muted"], linestyle=":", linewidth=1.2, zorder=3)

    summary = "\n".join(
        f"{row.ltv_bucket}: {row.mortgages:,} loans, {chf_millions(row.exposure)} "
        f"({row.exposure / buckets['exposure'].sum():.1%} of exposure)"
        for row in buckets.itertuples()
    )
    ax.text(0.01, 0.98, "LTV buckets (Low \u2264 60%, Medium \u2264 80%, High > 80%)\n" + summary,
            transform=ax.transAxes, ha="left", va="top", fontsize=8.5,
            bbox={"boxstyle": "round,pad=0.4", "facecolor": "white", "edgecolor": COLORS["grid"]})
    ax.set_xlabel("Current loan-to-value (outstanding principal / property value, %)")
    ax.set_ylabel("Number of mortgages")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.grid(axis="x", visible=False)
    ax.set_title(f"Mortgage portfolio LTV distribution ({len(loans):,} mortgages)")
    add_footnote(fig, "Bins of 2.5 percentage points. Dotted lines: LTV bucket limits. "
                      "Property values are current synthetic valuations.")
    return save(fig, "mortgage_ltv_distribution.png")


def plot_ftp_sensitivity(totals, by_segment):
    baseline = totals.loc[totals["shock_bps"] == 0, "scenario_margin"].iloc[0]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 4.8), gridspec_kw={"width_ratios": [1.3, 1], "wspace": 0.45})

    x = range(len(totals))
    colors = [COLORS["primary"] if s == 0 else "#84b9f3" for s in totals["shock_bps"]]
    ax1.bar(x, totals["scenario_margin"] / 1e6, width=0.6, color=colors, zorder=2)
    top = totals["scenario_margin"].max() / 1e6
    for xi, margin, change in zip(x, totals["scenario_margin"], totals["margin_change"]):
        delta = "baseline" if change == 0 else f"{change / 1e6:+,.1f}m"
        ax1.text(xi, margin / 1e6 + top * 0.02, f"{margin / 1e6:,.1f}m\n({delta})",
                 ha="center", va="bottom", fontsize=9)
    ax1.set_xticks(list(x), [f"{s:+d} bp\nFTP {r:.2%}" if s else f"0 bp\nFTP {r:.2%}"
                             for s, r in zip(totals["shock_bps"], totals["scenario_ftp_rate"])])
    ax1.tick_params(axis="x", colors=COLORS["text"], length=0)
    ax1.set_ylim(min(0, totals["scenario_margin"].min() / 1e6 * 1.2), top * 1.22)
    ax1.set_ylabel("Contribution margin (CHF million)")
    ax1.grid(axis="x", visible=False)
    ax1.set_title(f"Total contribution margin by FTP shift (baseline {chf_millions(baseline, 2)})")

    seg = ordered_segments(by_segment)
    y = list(range(len(seg)))[::-1]
    values = seg["margin_change"] / 1e6
    ax2.barh(y, values, height=0.6,
             color=[COLORS["negative"] if v < 0 else COLORS["primary"] for v in values], zorder=2)
    span = values.abs().max()
    for yi, v in zip(y, values):
        ax2.text(v + (0.03 * span if v >= 0 else -0.03 * span), yi, f"{v:+,.2f}m",
                 va="center", ha="left" if v >= 0 else "right", fontsize=9)
    ax2.set_xlim(min(values.min(), 0) - span * 0.35, max(values.max(), 0) + span * 0.35)
    ax2.axvline(0, color="#9e9e9e", linewidth=0.8)
    ax2.set_yticks(y, seg["segment"])
    ax2.tick_params(axis="y", colors=COLORS["text"], length=0)
    ax2.set_xlabel("Change in contribution margin (CHF million)")
    ax2.grid(axis="y", visible=False)
    shock = int(totals["shock_bps"].max())
    ax2.set_title(f"Margin change at {shock:+d} bp by segment")

    add_footnote(fig, (
        "Parallel shift of the single FTP rate. Change = (deposits - mortgage exposure) x rate shift; customer "
        "rates, balances and costs are held constant.\n"
        "Illustrative sensitivity of the profitability model, not an interest rate risk stress test."
    ))
    return save(fig, "ftp_sensitivity.png")


def main():
    apply_style()
    FIGURE_DIR.mkdir(parents=True, exist_ok=True)

    plot_benchmark(load_benchmark())

    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        plot_profitability(load_profitability(con))
        plot_maturity(load_maturity_profile(con))
        plot_ltv(*load_ltv(con))
        plot_ftp_sensitivity(*load_ftp_sensitivity(con))

    print("All figures generated.")


if __name__ == "__main__":
    main()

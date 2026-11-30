#!/usr/bin/env python3
"""Deterministic ROI math and guarded report writer for the Codex ROI workflow."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys


class ModelError(ValueError):
    pass


COMPONENT_CATEGORIES = {
    'implementation': ['Solution design & architecture', 'Data preparation & pipeline',
                       'Model development / API setup', 'Integration & testing',
                       'User training & change management', 'Project management',
                       'Contingency (15%)'],
    'infrastructure_monthly': ['Cloud compute', 'Data storage & transfer',
                               'AI/ML platform licenses', 'API costs', 'Monitoring & observability'],
    'training_one_time': ['End-user training', 'Technical team upskilling',
                          'Documentation & knowledge base', 'Change management program'],
    'training_annual': ['End-user training', 'Technical team upskilling',
                        'Documentation & knowledge base', 'Change management program'],
    'maintenance_annual': ['Model retraining & updates', 'Bug fixes & enhancements',
                           'Data pipeline maintenance', 'Security & compliance', 'Vendor management'],
}


def _number(obj, dotted, *, minimum=0.0, maximum=None):
    value = obj
    for key in dotted.split('.'):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ModelError(f'{dotted} must be a finite number')
    if value < minimum or (maximum is not None and value > maximum):
        bound = f'{minimum}..{maximum}' if maximum is not None else f'>= {minimum}'
        raise ModelError(f'{dotted} must be {bound}')
    return float(value)


def _fmt(value):
    if value is None:
        return 'Unknown'
    return '${:,.0f}'.format(value)


def _metrics(inputs, implementation, infra_monthly, benefit_factor=1.0, delay=0,
             time_realization=.5):
    costs = inputs['costs']
    benefits = inputs['benefits']
    fte_hours = (benefits['time']['fte'] * benefits['time']['hours_per_week'] *
                 benefits['time']['automation_rate'] * 52)
    time_value = fte_hours * benefits['time']['fte_cost'] / 2080 * time_realization
    error_value = (benefits['error']['annual_volume'] *
                   (benefits['error']['current_rate'] - benefits['error']['ai_rate']) *
                   benefits['error']['cost_per_error'])
    revenue = benefits['revenue']
    incremental_revenue = (revenue['annual_volume'] * revenue['expected_improvement'] *
                           revenue['revenue_per_unit'])
    revenue_value = incremental_revenue * revenue['operating_margin']
    risk_value = (benefits['risk']['expected_annual_loss'] *
                  benefits['risk']['reduction_rate'])
    annual = {'time_savings': time_value, 'error_reduction': error_value,
              'revenue_profit': revenue_value, 'risk_reduction': risk_value}
    steady_benefits = sum(annual.values()) * benefit_factor
    training_one = (costs['training_one_time']['low'] + costs['training_one_time']['high']) / 2
    training_ongoing = (costs['training_annual']['low'] + costs['training_annual']['high']) / 2
    maintenance = (costs['maintenance_annual']['low'] + costs['maintenance_annual']['high']) / 2
    recurring_annual = infra_monthly * 12 + training_ongoing + maintenance
    flows = []
    month_rows = []
    ramp = [0, 0, .25, .5, .5, .5, .75, .75, .75, 1, 1, 1]
    for month in range(1, 37):
        year_month = (month - 1) % 12 + 1
        if month <= 12:
            impl_cost = implementation / 3 if month <= 3 else 0
            infra_cost = infra_monthly
            training_cost = (training_one / 2 if month <= 2 else 0) + training_ongoing / 12
            maintenance_cost = maintenance / 12
            cost = impl_cost + infra_cost + training_cost + maintenance_cost
            ramp_month = year_month - delay
            if ramp_month <= 0:
                factor = 0
            elif ramp_month >= 12:
                factor = 1
            else:
                factor = ramp[ramp_month - 1]
            benefit = steady_benefits * factor / 12
        else:
            impl_cost = 0
            infra_cost = infra_monthly
            training_cost = training_ongoing / 12
            maintenance_cost = maintenance / 12
            cost = infra_cost + training_cost + maintenance_cost
            benefit = steady_benefits / 12
        flow = benefit - cost
        flows.append(flow)
        if month <= 12:
            month_rows.append({'month': month, 'implementation': impl_cost,
                               'infrastructure': infra_cost, 'training': training_cost,
                               'maintenance': maintenance_cost, 'total_cost': cost,
                               'benefit': benefit, 'net': flow})
    discount = inputs['discount_rate']
    npv = sum(flow / ((1 + discount / 12) ** (i + 1)) for i, flow in enumerate(flows))
    cumulative, payback = 0.0, None
    for row in month_rows:
        cumulative += row['net']
        row['cumulative'] = cumulative
        if payback is None and cumulative >= 0:
            payback = row['month']
    total_benefits = sum(row['benefit'] for row in month_rows) + steady_benefits * 2
    total_costs = (implementation + infra_monthly * 36 + training_one +
                   training_ongoing * 3 + maintenance * 3)
    investment_year1 = (implementation + infra_monthly * 12 + training_one +
                        training_ongoing + maintenance)
    roi = (total_benefits - total_costs) / total_costs * 100 if total_costs else None
    # Monthly cash flows; bracket positive and negative discount rates as needed.
    def rate_npv(rate):
        if rate <= -12:
            return math.inf
        return sum(flow / ((1 + rate / 12) ** (i + 1)) for i, flow in enumerate(flows))
    irr = None
    lo, hi = -11.999, 1200.0
    if rate_npv(lo) * rate_npv(hi) < 0:
        for _ in range(160):
            mid = (lo + hi) / 2
            if rate_npv(lo) * rate_npv(mid) <= 0:
                hi = mid
            else:
                lo = mid
        irr = (lo + hi) / 2 * 100
    return {'annual_benefits': annual, 'steady_state_benefits': steady_benefits,
            'recurring_annual_costs': recurring_annual, 'investment_year1': investment_year1,
            'tco_3_year': total_costs,
            'roi_3_year_percent': roi, 'npv_3_year': npv,
            'irr_annual_percent': irr, 'payback_month': payback,
            'monthly_cashflow': month_rows,
            'breakeven_benefit_percent': (total_costs / total_benefits * 100
                                          if total_benefits else None)}


def _validate(data):
    if not isinstance(data, dict):
        raise ModelError('input must be a JSON object')
    for field in ('client', 'initiative'):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ModelError(f'{field} is required')
    values = {
        'discount_rate': (0, 1),
        'costs.implementation.low': (0, None), 'costs.implementation.high': (0, None),
        'costs.infrastructure_monthly.low': (0, None), 'costs.infrastructure_monthly.high': (0, None),
        'costs.training_one_time.low': (0, None), 'costs.training_one_time.high': (0, None),
        'costs.training_annual.low': (0, None), 'costs.training_annual.high': (0, None),
        'costs.maintenance_annual.low': (0, None), 'costs.maintenance_annual.high': (0, None),
        'business.annual_revenue': (0, None), 'business.gross_margin': (0, 1),
        'benefits.time.fte': (0, None), 'benefits.time.hours_per_week': (0, 168),
        'benefits.time.automation_rate': (0, 1), 'benefits.time.fte_cost': (0, None),
        'benefits.error.annual_volume': (0, None), 'benefits.error.current_rate': (0, 1),
        'benefits.error.ai_rate': (0, 1), 'benefits.error.cost_per_error': (0, None),
        'benefits.revenue.annual_volume': (0, None),
        'benefits.revenue.current_metric': (0, 1),
        'benefits.revenue.expected_improvement': (0, 1),
        'benefits.revenue.revenue_per_unit': (0, None),
        'benefits.revenue.operating_margin': (0, 1),
        'benefits.risk.expected_annual_loss': (0, None),
        'benefits.risk.reduction_rate': (0, 1),
    }
    missing = []
    for field, (minimum, maximum) in values.items():
        number = _number(data, field, minimum=minimum, maximum=maximum)
        if number is None:
            missing.append(field)
    if missing:
        raise ModelError('unknown required inputs (provide values; use 0 only when explicitly confirmed): ' +
                         ', '.join(missing))
    if data['costs']['implementation']['high'] < data['costs']['implementation']['low']:
        raise ModelError('implementation high must be >= low')
    if data['costs']['infrastructure_monthly']['high'] < data['costs']['infrastructure_monthly']['low']:
        raise ModelError('infrastructure high must be >= low')
    for key in ('training_one_time', 'training_annual', 'maintenance_annual'):
        if data['costs'][key]['high'] < data['costs'][key]['low']:
            raise ModelError(f'{key} high must be >= low')
    components = data.get('cost_components', {})
    if not isinstance(components, dict):
        raise ModelError('cost_components must be an object keyed by cost group')
    for group, rows in components.items():
        if group not in COMPONENT_CATEGORIES or not isinstance(rows, dict):
            raise ModelError(f'invalid cost component group: {group}')
        for category, row in rows.items():
            if category not in COMPONENT_CATEGORIES[group] or not isinstance(row, dict):
                raise ModelError(f'{group} component {category!r} must contain low and high')
            low = _number({'row': row}, 'row.low', minimum=0)
            high = _number({'row': row}, 'row.high', minimum=0)
            if low is None or high is None:
                raise ModelError(f'{group} component {category!r} needs both low and high values')
            if high < low:
                raise ModelError(f'{group} component {category!r} high must be >= low')
    if data['benefits']['error']['ai_rate'] > data['benefits']['error']['current_rate']:
        raise ModelError('AI error rate must be <= current error rate')
    revenue = data['benefits']['revenue']
    if revenue['current_metric'] + revenue['expected_improvement'] > 1:
        raise ModelError('current metric plus absolute improvement must be <= 1')
    risks = data.get('assumptions_risks', [])
    if not isinstance(risks, list) or any(not isinstance(item, dict) for item in risks):
        raise ModelError('assumptions_risks must be a list of objects')
    return data


def calculate(data):
    if isinstance(data, dict) and 'initiatives' in data:
        client = data.get('client')
        initiatives = data.get('initiatives')
        if not isinstance(initiatives, list) or not 1 <= len(initiatives) <= 3:
            raise ModelError('initiatives must contain one to three selected initiatives')
        models = [calculate({'client': client, **initiative}) for initiative in initiatives]
        return {'client': client, 'initiative': 'Portfolio', 'models': models,
                'assumptions_risks': data.get('assumptions_risks', [])}
    data = _validate(json.loads(json.dumps(data)))
    impl = data['costs']['implementation']
    infra = data['costs']['infrastructure_monthly']
    base_impl = (impl['low'] + impl['high']) / 2
    base_infra = (infra['low'] + infra['high']) / 2
    cells = {}
    costs = {'best': (base_impl * .8, base_infra * .7),
             'expected': (base_impl, base_infra),
             'worst': (base_impl * 1.4, base_infra * 1.5)}
    benefits = {'optimistic': (1.3, -2, 1.0), 'base': (1.0, 0, .5),
                'pessimistic': (.6, 3, .5)}
    for cost_name, (implementation, infra_monthly) in costs.items():
        cells[cost_name] = {}
        for benefit_name, (factor, delay, time_realization) in benefits.items():
            cells[cost_name][benefit_name] = _metrics(data, implementation, infra_monthly,
                                                       benefit_factor=factor, delay=delay,
                                                       time_realization=time_realization)
    return {'client': data['client'], 'initiative': data['initiative'],
            'discount_rate': data['discount_rate'], 'business_inputs': data['business'],
            'benefit_inputs': data['benefits'], 'cost_inputs': data['costs'],
            'cost_components': data.get('cost_components', {}),
            'base': cells['expected']['base'], 'sensitivity': cells,
            'upside': cells['best']['optimistic'],
            'downside': cells['worst']['pessimistic'],
            'assumptions_risks': data.get('assumptions_risks', [])}


def _render(result):
    if 'models' in result:
        return (f"# ROI portfolio: {result['client']}\n\n"
                'Each initiative uses the same independently checkable cost, benefit, cash-flow, and metric contract. Figures are estimates in USD.\n\n' +
                '\n\n---\n\n'.join(_render(model) for model in result['models']))
    base = result['base']
    lines = [f"# ROI model: {result['initiative']}", '',
             f"Client: {result['client']}",
             'All figures are estimates in USD. Unknown business inputs were not imputed.', '',
             '## Financial inputs and cost model', '',
             f"Annual company revenue: {_fmt(result['business_inputs']['annual_revenue'])}; gross margin: {result['business_inputs']['gross_margin']:.1%}.",
             'Business context only; do not value incremental revenue using gross margin when operating margin was supplied.', '',
             '| Cost | Low | High |', '|---|---:|---:|']
    for key, label in [('implementation', 'Implementation (one-time)'),
                       ('infrastructure_monthly', 'Infrastructure (monthly)')]:
        row = result['cost_inputs'][key]
        lines.append(f"| {label} | {_fmt(row['low'])} | {_fmt(row['high'])} |")
    for key, label in [('training_one_time', 'Training (one-time)'),
                       ('training_annual', 'Training (annual ongoing)'),
                       ('maintenance_annual', 'Maintenance (annual)')]:
        row = result['cost_inputs'][key]
        lines.append(f"| {label} | {_fmt(row['low'])} | {_fmt(row['high'])} |")
    for group, categories in COMPONENT_CATEGORIES.items():
        lines += ['', f"### {group.replace('_', ' ').title()} components", '',
                  '| Category | Low | High |', '|---|---:|---:|']
        supplied = result['cost_components'].get(group, {})
        for category in categories:
            row = supplied.get(category) if isinstance(supplied, dict) else None
            if isinstance(row, dict) and isinstance(row.get('low'), (int, float)) and isinstance(row.get('high'), (int, float)):
                low, high = _fmt(row['low']), _fmt(row['high'])
            else:
                low = high = 'Unknown'
            lines.append(f'| {category} | {low} | {high} |')
    lines += ['', '## Benefits and formulas', '',
              'Time savings = FTE × hours/week × automation rate × 52 × loaded FTE cost / 2,080 × 50% realization.',
              'Error savings = annual volume × (current error rate − AI error rate) × cost per error.',
              'Incremental revenue = annual volume × expected metric improvement × revenue per unit; revenue profit = incremental revenue × operating margin.',
              'Risk reduction = expected annual loss × reduction rate.', '',
              '| Benefit | Annual value |', '|---|---:|']
    for name, value in base['annual_benefits'].items():
        lines.append(f'| {name.replace("_", " ").title()} | {_fmt(value)} |')
    lines += ['', '## 12-month base-case cash flow', '',
              '| Month | Implementation | Infrastructure | Training | Maintenance | Total cost | Time | Error | Revenue profit | Risk | Total benefits | Net | Cumulative |',
              '|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for row in base['monthly_cashflow']:
        scale = row['benefit'] / base['steady_state_benefits'] if base['steady_state_benefits'] else 0
        categories = [base['annual_benefits'][name] * scale for name in
                      ('time_savings', 'error_reduction', 'revenue_profit', 'risk_reduction')]
        lines.append(f"| {row['month']} | {_fmt(row['implementation'])} | {_fmt(row['infrastructure'])} | "
                     f"{_fmt(row['training'])} | {_fmt(row['maintenance'])} | {_fmt(row['total_cost'])} | " +
                     ' | '.join(_fmt(value) for value in categories) +
                     f" | {_fmt(row['benefit'])} | {_fmt(row['net'])} | {_fmt(row['cumulative'])} |")
    lines += ['', '## Financial summary', '',
              '| Metric | Base case |', '|---|---:|',
              f"| Total investment (Year 1) | {_fmt(base['investment_year1'])} |",
              f"| 3-year total cost of ownership | {_fmt(base['tco_3_year'])} |",
              f"| Annual steady-state benefits | {_fmt(base['steady_state_benefits'])} |",
              f"| Payback | {base['payback_month'] if base['payback_month'] is not None else 'Not within 12 months'} months |",
              f"| 3-year NPV at {result['discount_rate']:.1%} | {_fmt(base['npv_3_year'])} |",
              f"| Annual IRR | {base['irr_annual_percent']:.1f}%" if base['irr_annual_percent'] is not None else '| Annual IRR | No finite nonnegative root found |',
              f"| 3-year ROI | {base['roi_3_year_percent']:.1f}%" if base['roi_3_year_percent'] is not None else '| 3-year ROI | Unknown |',
              '', 'NPV discounts each month at the nominal annual discount rate divided by 12. Year 1 uses the ramp below; Years 2 and 3 use steady-state benefits and recurring costs.',
              'Benefit ramp: Months 1–2 0%, Month 3 25%, Months 4–6 50%, Months 7–9 75%, Months 10–12 100%.',
              'Base time-savings value assumes 50% realization as direct cost reduction; released capacity may instead be redeployed.', '']
    return '\n'.join(lines)


def _render_sensitivity(result):
    if 'models' in result:
        return (f"# ROI portfolio sensitivity: {result['client']}\n\n" +
                '\n\n---\n\n'.join(_render_sensitivity(model) for model in result['models']))
    costs = result['sensitivity']
    lines = [f"# Sensitivity analysis: {result['initiative']}", '',
             'Scenario definitions: optimistic benefits +30%, 100% time-savings realization, and 2-month faster ramp; base benefits use 50% time-savings realization; pessimistic benefits −40% and a 3-month delay. Best costs use implementation −20% and infrastructure −30%; expected costs use midpoints; worst costs use implementation +40% and infrastructure +50%.', '',
             '## 3-year NPV matrix', '',
             '| Cost case | Optimistic | Base | Pessimistic |', '|---|---:|---:|---:|']
    for cost_name in ('best', 'expected', 'worst'):
        cells = costs[cost_name]
        lines.append(f"| {cost_name.title()} | " + ' | '.join(
            _fmt(cells[b]['npv_3_year']) for b in ('optimistic', 'base', 'pessimistic')) + ' |')
    lines += ['', '## IRR and payback for every sensitivity case', '',
              '| Cost case | Benefit case | 3-year NPV | Annual IRR | Payback |',
              '|---|---|---:|---:|---:|']
    for cost_name in ('best', 'expected', 'worst'):
        for benefit_name in ('optimistic', 'base', 'pessimistic'):
            cell = costs[cost_name][benefit_name]
            irr = f"{cell['irr_annual_percent']:.1f}%" if cell['irr_annual_percent'] is not None else 'No finite root'
            payback = f"{cell['payback_month']} months" if cell['payback_month'] else '>12 months'
            lines.append(f"| {cost_name.title()} | {benefit_name.title()} | {_fmt(cell['npv_3_year'])} | {irr} | {payback} |")
    lines += ['', '## Scenario metrics', '',
              '| Case | NPV | IRR | Payback |', '|---|---:|---:|---:|']
    for name, model in [('Upside', result['upside']), ('Base', result['base']),
                        ('Downside', result['downside'])]:
        irr = f"{model['irr_annual_percent']:.1f}%" if model['irr_annual_percent'] is not None else 'No finite root'
        payback = f"{model['payback_month']} months" if model['payback_month'] else '>12 months'
        lines.append(f"| {name} | {_fmt(model['npv_3_year'])} | {irr} | {payback} |")
    base = result['base']
    lines += ['', '## Breakeven', '',
              f"Expected 3-year costs: {_fmt(base['tco_3_year'])}.",
              f"Base benefits required for undiscounted 3-year cost recovery: {base['breakeven_benefit_percent']:.1f}% of modeled total benefits." if base['breakeven_benefit_percent'] is not None else 'Breakeven share is unknown because modeled benefits are zero.',
              '', '## Assumptions and risks', '',
              '| Assumption | Impact if wrong | Likelihood | Mitigation |', '|---|---|---|---|']
    risks = result['assumptions_risks']
    if risks:
        for item in risks[:5]:
            lines.append('| ' + ' | '.join(str(item.get(k, 'Unknown')).replace('|', '\\|')
                         for k in ('assumption', 'impact', 'likelihood', 'mitigation')) + ' |')
    else:
        lines.append('| Not provided | Unknown | Unknown | Confirm with client before decision |')
    lines += ['', 'Recommendation: Conservative decisions should withstand the downside case; balanced decisions use base; aggressive decisions rely on upside. Have the client select risk tolerance.', '']
    return '\n'.join(lines)


def write_reports(result, project_root):
    client = result['client']
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', client):
        raise ModelError('client must be a simple client directory name')
    root = Path(project_root).resolve(strict=True)
    target = root / 'clients' / client / 'assessment'
    current = root
    for component in ('clients', client, 'assessment'):
        current = current / component
        if current.is_symlink():
            raise ModelError(f'refusing symlink in client output path: {current}')
    if not target.is_dir():
        raise ModelError(f'client assessment directory must already exist: {target}')
    resolved = target.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ModelError('output directory escapes the shared client workspace')
    roi = resolved / 'roi-model.md'
    sensitivity = resolved / 'sensitivity-analysis.md'
    if roi.exists() or sensitivity.exists():
        raise ModelError('refusing to overwrite an existing ROI report')
    contents = {_render(result): roi, _render_sensitivity(result): sensitivity}
    created = []
    try:
        for body, path in contents.items():
            with path.open('x', encoding='utf-8') as stream:
                stream.write(body)
            created.append(path)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return [str(roi), str(sensitivity)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', help='JSON file with all required financial inputs')
    parser.add_argument('--write', action='store_true',
                        help='write two reports into an existing shared client assessment folder')
    parser.add_argument('--project-root', help='required with --write; shared project root')
    args = parser.parse_args(argv)
    try:
        if args.input == '-':
            data = json.load(sys.stdin)
        else:
            with open(args.input, encoding='utf-8') as stream:
                data = json.load(stream)
        result = calculate(data)
        if args.write:
            if not args.project_root:
                raise ModelError('--project-root is required with --write')
            result['written_files'] = write_reports(result, args.project_root)
        print(json.dumps(result, indent=2))
    except (OSError, json.JSONDecodeError, ModelError) as exc:
        print(f'roi-calculator: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

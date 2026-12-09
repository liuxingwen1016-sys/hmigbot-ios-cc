"""Source-owned expectations for an explicitly selected, free implementation strategy.

Target code shape and target locators are deliberately absent from this payload.
The ordinary page Spec and approved UI inventory remain the authority.
"""
from copy import deepcopy
import hashlib
import json
import re

POLICY = 'contract-driven-v1'


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def checksum(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def enabled(data):
    value = data.get('implementation_policy')
    if value is not None and value != POLICY:
        raise ValueError('unsupported implementation_policy')
    return value == POLICY


def expectations(data):
    """Project source semantics, retaining unknowns and every source obligation."""
    groups = {
        'component': ('components', {'target_component', 'native_control'}),
        'layout': ('layout', set()),
        'state': ('states', {'target_property', 'target_type', 'producer_page', 'entry'}),
        'interaction': ('interactions', {'target_handler', 'handler_page', 'entry', 'reuse_group'}),
    }
    obligations = {}
    for kind, (name, target_fields) in groups.items():
        for row in data[name]:
            ident = kind + ':' + row['id']
            if ident in obligations:
                raise ValueError('duplicate source obligation')
            obligations[ident] = {k: deepcopy(v) for k, v in row.items() if k not in target_fields}
            # A recipe is optional target code; its evidenced source style is not.
            if kind == 'component' and 'native_control' in row:
                control = row['native_control']
                obligations[ident]['source_native_control'] = {
                    k: deepcopy(v) for k, v in control.items()
                    if k not in {'target_component', 'template', 'template_sha256'}
                }
                if 'bindings' in control:
                    obligations[ident]['source_native_control']['bindings'] = [
                        {k: deepcopy(v) for k, v in binding.items() if k != 'parameter'}
                        for binding in control['bindings']]
    for name, fact in data['native_facts'].items():
        obligations['native_fact:' + name] = deepcopy(fact)
    for ac in sorted({ac for row in data['interactions'] for ac in row['acceptance']}):
        obligations['ac:' + ac] = {'acceptance_id': ac}
    return {'schema_version': 1, 'page_id': data['page_id'], 'source': deepcopy(data['source']),
            'obligations': obligations, 'scenarios': deepcopy(data.get('validation_scenarios', [])),
            'native_pending': sorted(name for name, fact in data['native_facts'].items()
                                     if fact['status'] == 'unknown')}


def validate(data, source_binding):
    active = enabled(data)
    if 'validation_scenarios' in data and not active:
        raise ValueError('validation_scenarios requires explicit contract-driven-v1')
    if not active:
        return
    source = expectations(data)
    scenarios = source['scenarios']
    if not isinstance(scenarios, list):
        raise ValueError('validation_scenarios must be a list')
    seen = set()
    for scenario in scenarios:
        if (not isinstance(scenario, dict) or set(scenario) != {'id', 'source', 'steps'}
                or not isinstance(scenario['id'], str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', scenario['id']) is None
                or scenario['id'] in seen or not isinstance(scenario['steps'], list) or not scenario['steps']):
            raise ValueError('source scenarios need unique identities, anchors and nonempty steps')
        seen.add(scenario['id'])
        source_binding(scenario, 'scenario ' + scenario['id'])
        steps = set()
        for step in scenario['steps']:
            if (not isinstance(step, dict) or set(step) - {'id', 'action', 'value', 'expect', 'ui_expect', 'requirements'}
                    or not isinstance(step.get('id'), str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', step['id']) is None or step['id'] in steps
                    or not isinstance(step.get('action'), str) or not step['action'].strip()
                    or not isinstance(step.get('expect'), dict) or not step['expect']
                    or not isinstance(step.get('requirements'), list) or not step['requirements']
                    or any(not isinstance(n, str) or n not in source['obligations'] for n in step['requirements'])
                    or len(step['requirements']) != len(set(step['requirements']))):
                raise ValueError('scenario step must bind source requirements, action and independent expected values')
            if 'ui_expect' in step and (not isinstance(step['ui_expect'],dict) or not step['ui_expect']):
                raise ValueError('source UI expectations must be explicit nonempty observations')
            # Reject NaN and non JSON data before a target adapter ever sees this plan.
            json.dumps(step, allow_nan=False)
            steps.add(step['id'])


def plan_fields(data):
    if not enabled(data):
        return {}
    value = expectations(data)
    return {'implementation_policy': POLICY, 'source_expectations': value,
            'source_expectations_sha256': checksum(value)}

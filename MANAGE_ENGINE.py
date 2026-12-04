__version__ = '20260514.000'

import urllib.parse

'''
    Provides methods to call Manage Engine Service Desk API for ticket creation and update

    version:    20241111.000    initial 
                20250207.000    add routines for getting individual requests and notes
                                hardcoded new values into the request creation based on customer provided defaults
                                todo: consider making these config items
                20250210.000    added support for request ticket impact, urgency, category and subcategory in config
                20250210.001    added support for item in config
                20250210.002    fixed default entries for request tickets; keys are present only when a value is specified
                20250225.000    added support for stellar => ME sync for score, status and notes
                20250508.000    fixed an issue with get_request - assigned return_code with default value
                20250624.000    improved error handling on get_customers
                20260108.000    added config items for request type and mode
                20260112.000    enhanced the ticket create urgency with the option of matching the priority string
                20260113.000    updates to get_requests, get_request_note and get_request_notes to add verbosity to error message
                20260127.000    update to the get_me_url method to return a different base url than what was used prior (API url)
                20260514.000    truncated exception on get_request due to excessively long webpage returns on error

'''

from datetime import datetime
from time import time
import requests
import json
import re
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
from urllib.parse import urlencode


class StellarManageEngine:

    def __init__(self, logger, config={}):
        self.l = logger
        self.l.info('StellarManageEngine version: [{}]'.format(__version__))
        self.headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/vnd.manageengine.v3+json'}
        self.me_url = config.get('manage_engine_url')
        self.me_link_base_url = config.get('manage_engine_link_base')
        self.me_token_url = config.get('token_url')
        self.me_code = config.get('manage_engine_code', '')
        self.me_client_id = config.get('manage_engine_client_id')
        self.me_client_secret = config.get('manage_engine_client_secret')
        self.me_refresh_token = config.get('manage_engine_refresh_token', '')
        # self.me_template_name = config.get('template_name', '') # no longer needed as of 2025/01/06
        self.me_subject_prefix = config.get('subject_prefix', '')
        self.oauth = {"token": '', "expires": 0}
        self.sla = config.get('SLA', [])
        self.customers = {}
        self.customer_name_map = config.get('tenant_to_customer_map', [])
        self.me_fallback_company = config.get('menage_engine_fallback_company', '')
        self.me_tenant_regex = config.get('tenant_regex', '')
        ''' added 20250210.000 / 001'''
        self.me_request_ticket_impact = config.get('request_ticket_impact', '')
        self.me_request_ticket_urgency = config.get('request_ticket_urgency', '')
        self.me_request_ticket_category = config.get('request_ticket_category', '')
        self.me_request_ticket_subcategory = config.get('request_ticket_subcategory', '')
        self.me_request_ticket_item = config.get('request_ticket_item', '')
        self.me_request_ticket_level = config.get('request_ticket_level', '')
        ''' added 20260108.000 '''
        self.me_request_type = config.get('request_type', '')
        self.me_request_mode = config.get('request_mode', '')

    def get_version(self):
        return __version__

    def get_request(self, request_id):
        ret = {}
        return_code = 0
        path = "api/v3/requests/{}/".format(request_id)
        url = "{}/{}".format(self.me_url, path)
        try:
            r = requests.get(url=url, headers=self._get_auth_header())
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                if 'request' in ret:
                    ret = ret.get('request', ret)
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = str("Cannot GET request: [{}] [{} {}]".format(request_id, return_code, e))[:250]
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def get_requests_test(self, request_id):
        self.l.info("Fetching Requests")
        ret = {}
        path = "api/v3/requests"
        url = "{}/{}".format(self.me_url, path)
        # ts = (int(time()) - (60 * 60 * hours_back)) * 1000  # 24 hours ago
        # filters = {"field": "created_time", "condition": "gt", "value": ts}
        filters = {"field": "last_updated_time", "condition": "gt", "value": 1738698565990}
        filters['children'] = [{"field": "id", "condition": "eq", "value": request_id, "logical_operator": "AND"}]
        # filters = {"field": "id", "condition": "eq", "value": request_id}
        ret = self._get_list_request(url, 'requests', additional_filters=filters)
        return ret

    def get_requests(self, hours_back=None):
        self.l.info("Fetching Requests")
        if not hours_back:
            hours_back = 24
        ret = {}
        path = "api/v3/requests"
        url = "{}/{}".format(self.me_url, path)
        ts = (int(time()) - (60 * 60 * hours_back)) * 1000  # 24 hours ago
        # filters = {"field": "created_time", "condition": "gt", "value": ts}
        filters = {"field": "last_updated_time", "condition": "gt", "value": ts}
        ret = self._get_list_request(url, 'requests', additional_filters=filters)
        return ret

    def create_request(self, summary, description, case_score, tenant_name):
        ret = {}
        path = "api/v3/requests"
        url = "{}/{}".format(self.me_url, path)

        customer_id = self._get_customer_id(tenant_name)
        me_priority_name = self._get_sla(case_score)
        if self.me_subject_prefix:
            summary = "{} {}".format(self.me_subject_prefix, summary)

        input_data = {
            "request": {
                "subject": "{}".format(summary),
                "description": "{}".format(description),
                "priority": {
                    "name": "{}".format(me_priority_name)
                },
                #"request_type": {"name": "Incident"},
                "mode": {"name": "API"}
            }
        }
        if self.me_request_ticket_urgency:
            if self.me_request_ticket_urgency == "_SLA_":
                input_data['request']['urgency'] = {"name": "{}".format(me_priority_name)}
            else:
                input_data['request']['urgency'] = {"name": "{}".format(self.me_request_ticket_urgency)}
        if self.me_request_ticket_impact:
            input_data['request']['impact'] = {"name": "{}".format(self.me_request_ticket_impact)}
        if self.me_request_ticket_category:
            input_data['request']['category'] = {"name": "{}".format(self.me_request_ticket_category)}
        if self.me_request_ticket_subcategory:
            input_data['request']['subcategory'] = {"name": "{}".format(self.me_request_ticket_subcategory)}
        if self.me_request_ticket_item:
            input_data['request']['item'] = {"name": "{}".format(self.me_request_ticket_item)}
        if self.me_request_ticket_level:
            input_data['request']['level'] = {"name": "{}".format(self.me_request_ticket_level)}
        if self.me_request_type:
            input_data['request']['request_type'] = {"name": "{}".format(self.me_request_type)}
        if self.me_request_mode:
            input_data['request']['mode'] = {"name": "{}".format(self.me_request_mode)}

        if customer_id:
            self.l.debug("Using customer id: [{}] for customer: [{}]".format(customer_id, tenant_name))
            input_data['request']['customer'] = {"id": customer_id}
        else:
            raise Exception("No customer ID match - request will be created in default customer")
        data = urlencode({"input_data":json.dumps(input_data)}).encode('utf-8')
        try:
            r = requests.post(url=url, headers=self._get_auth_header(), data=data)
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                ret = ret.get('request', {})
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform POST request: [{} {}]".format(return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def resolve_request(self, request_id, case_status=None):
        ret = {}
        if case_status == None:
            case_status = 'Resolved'
        path = "api/v3/requests/{}".format(request_id)
        url = "{}/{}".format(self.me_url, path)
        input_data = {
            "request": {
                "status": {
                    "name": "Resolved"
                },
                "resolution": {
                    "content": "The Stellar Cyber case has been moved to a {} state, therefore resolving this request".format(case_status)
                }
            }
        }
        data = urlencode({"input_data":json.dumps(input_data)}).encode('utf-8')
        try:
            r = requests.put(url=url, headers=self._get_auth_header(), data=data)
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                ret = ret.get('request', {})
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform PUT request to update score: [{} {}]".format(return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def get_request_notes(self, request_id):
        ret = {}
        path = "api/v3/requests/{}/notes/".format(request_id)
        url = "{}/{}".format(self.me_url, path)
        try:
            r = requests.get(url=url, headers=self._get_auth_header())
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                ret = ret.get('notes', ret)
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot GET request notes: [{}] [{} {}]".format(request_id, return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def get_request_note(self, request_id, note_id):
        ret = {}
        path = "api/v3/requests/{}/notes/{}".format(request_id, note_id)
        url = "{}/{}".format(self.me_url, path)
        try:
            r = requests.get(url=url, headers=self._get_auth_header())
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot GET request note: [{}] [{} {}]".format(request_id, return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def create_note(self, request_id, note_text):
        ret = {}
        path = "api/v3/requests/{}/notes".format(request_id)
        url = "{}/{}".format(self.me_url, path)
        self.l.info("Adding note: [request id: {}] [note: {}]".format(request_id, note_text))
        input_data = {
            "request_note": {
                "notify_technician": True,
                "description": "{}".format(note_text),
            }
        }
        data = urlencode({"input_data": json.dumps(input_data)}).encode('utf-8')
        try:
            r = requests.post(url=url, headers=self._get_auth_header(), data=data)
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                ret = ret.get('request', {})
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform POST request to create note: [{} {}]".format(return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def update_score(self, request_id, case_score):
        ret = {}
        path = "api/v3/requests/{}".format(request_id)
        url = "{}/{}".format(self.me_url, path)
        me_priority_name = self._get_sla(case_score)
        input_data = {
            "request": {
                "priority": {
                    "name": "{}".format(me_priority_name)
                }
            }
        }
        data = urlencode({"input_data":json.dumps(input_data)}).encode('utf-8')
        try:
            r = requests.put(url=url, headers=self._get_auth_header(), data=data)
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                ret = ret.get('request', {})
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform PUT request to update score: [{} {}]".format(return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def update_technician(self, request_id, technician_email):
        ret = {}
        path = "api/v3/requests/{}".format(request_id)
        url = "{}/{}".format(self.me_url, path)
        input_data = {
            "request": {
                "technician": {
                    "email_id": "{}".format(technician_email)
                }
            }
        }
        data = urlencode({"input_data":json.dumps(input_data)}).encode('utf-8')
        try:
            r = requests.put(url=url, headers=self._get_auth_header(), data=data)
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                ret = ret.get('request', {})
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform PUT request to update score: [{} {}]".format(return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret
    def get_customers(self):
        ret = {}
        return_code = 500
        path = "api/v3/customers"
        url = "{}/{}".format(self.me_url, path)
        try:
            r = requests.get(url=url, headers=self._get_auth_header())
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                result = r.json()
                customers = result.get('customers', [])
                for customer in customers:
                    cust_name = customer.get('name', '')
                    cust_id = customer.get('id', '')
                    if cust_name and cust_id:
                        self.customers[cust_name] = cust_id
                # self.l.debug(json.dumps(customer_ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform GET request on path: [{}] [{} {}]".format(path, return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def get_problems(self):
        self.l.info("Fetching Problems")
        ret = {}
        path = "api/v3/problems"
        url = "{}/{}".format(self.me_url, path)
        ts = (int(time()) - (60 * 60 * 1)) * 1000  # 24 hours ago
        filters = {"field": "created_time", "condition": "gte", "value": ts}
        ret = self._get_list_request(url, 'problems', additional_filters=filters)
        return ret

    def get_problem(self, problem_id):
        ret = {}
        path = "api/v3/problems/{}/".format(problem_id)
        url = "{}/{}".format(self.me_url, path)
        try:
            r = requests.get(url=url, headers=self._get_auth_header())
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform GET request: [{} {}]".format(return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def create_problem(self, summary, description, case_score, tenant_name):
        ret = {}
        path = "api/v3/problems"
        url = "{}/{}".format(self.me_url, path)
        template_id = self._get_template_id_from_tenant_name(tenant_name, case_score)
        input_data = {
            "problem": {
                "title": "{}".format(summary),
                "description": "{}".format(description),
                "template": {
                    "id": "{}".format(template_id)
                },
                "reported_by": None,
                "closed_time": None,
                "attachments": []
            }
        }
        data = urlencode({"input_data":json.dumps(input_data)}).encode('utf-8')
        try:
            r = requests.post(url=url, headers=self._get_auth_header(), data=data)
            return_code = r.status_code
            if 200 <= r.status_code <= 299:
                ret = r.json()
                ret = ret.get('problem', {})
                # self.l.debug(json.dumps(ret, sort_keys=True, indent=4))
            else:
                ret = {"error": r.text}
                raise Exception("{}".format(r.text))

        except Exception as e:
            msg = "Cannot perform POST request: [{} {}]".format(return_code, e)
            ret = {"error": msg}
            self.l.error(msg)

        return ret

    def get_templates(self):
        self.l.info("Loading templates")
        template_name = self.me_template_name
        if not template_name:
            raise Exception("No template name defined - cannot continue")
        ret = {}
        path = "api/v3/request_templates"
        url = "{}/{}".format(self.me_url, path)
        filters = {"field": "name", "condition": "is", "value": template_name}
        templates = self._get_list_request(url, 'request_templates', additional_filters=filters)
        for template in templates:
            pt_id = template.get('id', None)
            if pt_id:
                if not template.get('inactive', True):
                    if pt_id not in ret:
                        ret[pt_id] = {}
                    ret[pt_id] = {
                        "name": template.get('name', ''),
                        "comments": template.get('comments', ''),
                        "customer_name": template.get('customer', {}).get('name', ''),
                        "customer_id": template.get('customer', {}).get('id', '')
                    }
        if not len(ret):
            raise Exception("No templates found matching name: {}".format(template_name))
        self.templates = ret
        return ret

    def get_refresh_token(self):
        tokens = {}
        url = self.me_token_url
        header = {'Content-Type': 'application/x-www-form-urlencoded'}
        data = {'code': self.me_code,
                'client_id': self.me_client_id,
                'client_secret': self.me_client_secret,
                'grant_type': 'authorization_code'}
        r = requests.post(url, headers=header, data=data)
        if 200 <= r.status_code <= 299:
            tokens = r.json()
        else:
            err_msg = "Failed to obtain refresh_token: {} {}".format(r.status_code, r.text)
            raise Exception(err_msg)
        return tokens

    def get_me_url(self, me_id):
        # url = "{}/ui/requests/{}/details".format(self.me_url, me_id)
        url = "{}/{}/details".format(self.me_link_base_url, me_id)
        return url

    def _get_sla(self, case_score):
        me_priority_name = "Normal"
        try:
            event_score = float(case_score)
            sla = self.sla
            if sla:
                for me_priority_name in sla:
                    if event_score >= sla[me_priority_name]['min']:
                        break
            self.l.info("Setting ticket priority: [{}]".format(me_priority_name))
        except:
            self.l.error("Problem with setting ticket priority")
        return (me_priority_name)

    def _get_list_request(self, url, list_type='problem_templates', additional_filters=None):
        ret = []
        more_data = True
        row_count = 10
        page = 0
        while more_data:
            page += 1
            list_info = {"list_info": {"row_count": row_count, "page": page}}
            if additional_filters:
                list_info['list_info']['search_criteria'] = additional_filters
            params = {"input_data": json.dumps(list_info)}
            try:
                r = requests.get(url=url, headers=self._get_auth_header(), params=params)
                return_code = r.status_code
                if 200 <= r.status_code <= 299:
                    r_json = r.json()
                    more_data = r_json.get('list_info', {}).get('has_more_rows', False)
                    this_list = r_json.get(list_type, [])
                    if this_list:
                        ret.extend(this_list)
                else:
                    ret = {"error": r.text}
                    raise Exception("{}".format(r.text))

            except Exception as e:
                msg = "Cannot perform GET request: [{} {}]".format(return_code, e)
                ret = {"error": msg}
                self.l.error(msg)
                break

        return ret

    def format_nested_json(self, json_value: dict):
        """
        *ITEM*      makes bold
        * ITEM      is a first level bulleted string
        ** ITEM     is a second level and so forth
        """
        ob_str = "<ul>"
        for ob_lists in json_value:
            ob_str += "<li>{}</li>".format(ob_lists)
            ob_list = json_value.get(ob_lists, [])
            for ob_item in ob_list:
                tmp_str = ''
                for k in ob_item:
                    tmp_str += "<li>{}: {}</li>".format(k, ob_item.get(k, ''))
                tmp_str = tmp_str.rstrip(' | ')
                ob_str += "<ul>{}</ul>".format(tmp_str)
        ob_str += "</ul>"
        return ob_str

    def format_nested_list(self, list_of_items: list):
        """
        * ITEM      is a first level bulleted string
        """
        ob_str = "<ul>"
        for list_item in list_of_items:
            ob_str += "<li>{}</li>".format(list_item)
        ob_str += "</ul>"
        return ob_str

    def _get_template_id_from_tenant_name(self, tenant_name, recurse=None):
        if not recurse:
            recurse = True
        template_id = ''
        if tenant_name in self.customer_name_map:
            tenant_name = self.customer_name_map[tenant_name]
        if self.me_tenant_regex:
            match = re.match(self.me_tenant_regex, tenant_name)
            if match:
                tenant_name = match.group(1)
        for template in self.templates:
            if tenant_name == self.templates[template]['customer_name']:
                template_id = template
                break
        if not template_id and recurse:
            ''' use the fallback company '''
            self.l.warn("No company match for [{}] - using fallback: [{}]".format(tenant_name, self.me_fallback_company))
            template_id = self._get_template_id_from_tenant_name(tenant_name=self.me_fallback_company, recurse=False)

        return template_id

    def _get_customer_id(self, customer_name, recurse=None):
        if not recurse:
            recurse = True
        customer_id = ''
        if customer_name in self.customers:
            customer_id = self.customers[customer_name]
        if not customer_id:
            customer_id = self._get_customer_id(self.me_fallback_company, recurse=False)
        return customer_id

    def _get_auth_header(self):
        ts = time()
        current_token = self.oauth.get('token', '')
        current_exp = int(self.oauth.get('exp', 0))
        if ts < current_exp and current_token:
            pass
        else:
            url = self.me_token_url
            # header = {'Content-Type': 'application/x-www-form-urlencoded'}
            data = {'refresh_token': self.me_refresh_token,
                    'client_id': self.me_client_id,
                    'client_secret': self.me_client_secret,
                    'grant_type': 'refresh_token'}
            r = requests.post(url, headers=self.headers, data=data)
            if 200 <= r.status_code <= 299:
                tokens = r.json()
                current_token = tokens.get('access_token', '')
                current_exp = ts + int(tokens.get('expires_in', 0))
                header_string = 'Zoho-oauthtoken {}'.format(current_token)
                self.oauth['token'] = current_token
                self.oauth['exp'] = current_exp
                self.headers['Authorization'] = header_string
            else:
                err_msg = "Failed to obtain bearer token ... cannot continue: {} {}".format(r.status_code, r.text)
                raise Exception(err_msg)
        return self.headers






#!/usr/bin/env python3

__version__ = '20261204.000'

'''
    version history
        20241111.000    initial build
        20250207.000    many improvements regarding sync
                        - ME -> stellar state (resolved generates comment, closed sloses stellar case)
                        - ME -> notes add comments to stellar case
                        - ME errors on a request stop future processing of that request 
        20250207.001    slight fix for updating the local db with correct ticket timestamp
        20250225.000    added several sync functions for stellar status, comments and score
        20250311.000    updated error handling for ME technician check
        20250311.001    more error handling for ME technician check and also for unassigning stellar case assignee
        20250311.002    closing stellar case when ME ticket is resolved (as well as closed)
        20250312.000    moved checkpoint write to the end of the loop to account for errors causing a skip over
                        which would result in missing records
        20250312.001    added sync'd ticket counter
        20250506.000    added new logging util for general console, file, webhook and slack logging
        20250508.000    adding domain mapping "map_email_domains" due to new cust request (affects config)
        20250516.000    added better tracking for loop iteration to webhook output
        20250710.000    added support for updated case API capabilites that allow for resolution type and alert updates
        20260511.000    fixed case comment with the ME url (removed brackets)
        20260511.001    enhanced debugging messages
        20260512.000    added manage engine retry limit for when errors are experienced in polling ME tickets
        20260513.000    using manage engine created_time on initial timestamp sync rather than last_updated_time
                        this was causing issues when auto-assignment was taking place
        20261203.000    several updates to containerize the service
        20261204.000    added dry run switch to facilitate testing

'''

__usage__ = '''
Enable sync between stellar cases and manage engine service desk tickets
'''

import argparse
import yaml
import STELLAR_UTIL
from MANAGE_ENGINE import StellarManageEngine
from LOGGER_UTIL import logger_util
from time import time, sleep
import os, traceback
import json
from io import StringIO
from html.parser import HTMLParser

class MLStripper(HTMLParser):
    def __init__(self):
        super().__init__()
        self.reset()
        self.strict = False
        self.convert_charrefs= True
        self.text = StringIO()
    def handle_data(self, d):
        self.text.write(d)
    def get_data(self):
        return self.text.getvalue()

def is_json(myjson):
  try:
    json.dumps(myjson)
  except ValueError as e:
    return False
  return True


parser = argparse.ArgumentParser(usage=__usage__)
parser.add_argument("-c", "--config", help='use yaml config (default: config.yaml)', dest='yaml_config',
                    default='config.yaml')
parser.add_argument('-l', '--log-file', help='Write stdout to logfile', dest='logfile', default='')
parser.add_argument('-d', '--debug', help='Turn on debug/verbose logging', dest='verbose', action='store_true')
parser.add_argument('--token-init', help=argparse.SUPPRESS, dest='TOKEN_INIT', default=False, action='store_true')
parser.add_argument('-p', '--persistent-volume',
                    help='Path to persistent volume that contains the in-sync database and checkpoint timestamp files. \
                     If empty, then current directory is used and if not prepended with "/", relative paths are assumed. \
                     (NOTE: db and checkpoint files are created automatically) ', dest='data_volume', default='')
args = parser.parse_args()
l = logger_util(args)


def get_env():
    env_config = {}
    manage_engine_url = os.environ.get("ME_URL", '')
    manage_engine_link_base = os.environ.get("ME_LINK_BASE", '')
    token_url = os.getenv("ME_TOKEN_URL", '')
    manage_engine_code = os.getenv("ME_CODE", '')
    manage_engine_client_id = os.getenv("ME_CLIENT_ID", '')
    manage_engine_client_secret = os.getenv("ME_CLIENT_SECRET", '')
    manage_engine_refresh_token = os.getenv("ME_REFRESH_TOKEN", '')
    stellar_dp = os.getenv("STELLAR_DP", '')
    stellar_user = os.getenv("STELLAR_USER", '')
    stellar_api_key = os.getenv("STELLAR_API_KEY", '')
    stellar_rbac_user = int(os.getenv("STELLAR_RBAC_USER", 1))
    stellar_saas = int(os.getenv('STELLAR_SAAS', 1))
    webhook_ingest_url = os.getenv('WEBHOOK_INGEST_URL', '')
    webhook_ingest_key = os.getenv('WEBHOOK_INGEST_KEY', '')
    slack_workflow_url = os.getenv('SLACK_WORKFLOW_URL', '')
    slack_source_tag = os.getenv('SLACK_SOURCE_TAG', '')
    if (manage_engine_url and manage_engine_link_base and token_url and manage_engine_refresh_token and stellar_api_key):
        env_config['manage_engine_url'] = manage_engine_url
        env_config['manage_engine_link_base'] = manage_engine_link_base
        env_config['token_url'] = token_url
        env_config['manage_engine_code'] = manage_engine_code
        env_config['manage_engine_client_id'] = manage_engine_client_id
        env_config['manage_engine_client_secret'] = manage_engine_client_secret
        env_config['manage_engine_refresh_token'] = manage_engine_refresh_token
        env_config['stellar_dp'] = stellar_dp
        env_config['stellar_user'] = stellar_user
        env_config['stellar_api_key'] = stellar_api_key
        env_config['stellar_new_rbac_user_auth'] = stellar_rbac_user
        env_config['stellar_saas'] = stellar_saas
        env_config['webhook_ingest_url'] = webhook_ingest_url
        env_config['webhook_ingest_key'] = webhook_ingest_key
        env_config['slack_workflow_url'] = slack_workflow_url
        env_config['slack_source_tag'] = slack_source_tag
    else:
        raise Exception("Missing environmental variables for API keys")
    return env_config


def format_case_description(case_name, tenant_name, case_summary, case_score, case_observables, alerts, stellar_url):
    case_description = "<a href={}>{}</a><br/><br/>".format(stellar_url, case_name)
    case_description += "<b>Tenant:</b> {}<br/><br/>".format(tenant_name)
    case_description += "<b>Score:</b> {}<br/><br/>".format(case_score)
    case_description += "<b>Summary:</b><br/>{}<br/><br/>".format(case_summary.replace("\n", "<br/>"))
    case_description += "<b>Observables:</b><br/>{}<br/><br/>".format(case_observables)
    case_description += "<b>Security Alerts:</b><br/>{}<br/><br/>".format(alerts)
    return case_description


def check_status(r_request):
    ''' check for a resolved or closed state of a ticket '''
    ''' return the resolved and / or closed comments in a dict '''
    ret = {"state": 0, "comment": ""}
    try:
        # what is our status
        r_status = r_request.get('status', {}).get('name', 'Open')
        if r_status.lower() == "closed":
            ret["state"] = 2
            ret["comment"] = r_request.get('closure_info', {}).get('closure_comments', '')
        elif r_status.lower() == "resolved":
            ret["state"] = 1
            ret["comment"] = strip_tags(r_request.get('resolution', {}).get('content', ''))
    except:
        l.warning("There was a problem reading the request ticket for status")
    return ret


def get_note_text(r_notes, baseline_ts):
    ''' note text to be extracted from all notes that are created after the baseline_ts and returned as a list '''
    ret = []
    try:
        for r_note in r_notes:
            note_ts = r_note.get('created_time', {}).get('value', 0)
            if int(note_ts) > baseline_ts:
                note_creator = r_note.get('created_by', {}).get('name', '')
                note_text = r_note.get('description', '')
                note_time = r_note.get('created_time', {}).get('display_value', '')
                stellar_comment = "ME note created at {} by {} stating: [{}]".format(note_time, note_creator, note_text)
                ret.append(stellar_comment)
    except:
        l.error("Trouble reading notes")
    return ret


def map_email_domains(pre_mapped_email_address):
    ret = pre_mapped_email_address
    if pre_mapped_email_address:
        ret = _ME_STELLAR_EMAIL_MAP_.get(pre_mapped_email_address, pre_mapped_email_address)
    return ret


def strip_tags(html):
    s = MLStripper()
    s.feed(html)
    return s.get_data()


if __name__ == "__main__":

    try:
        with open(args.yaml_config, 'r') as config_file:
            config = yaml.safe_load(config_file)
            config.update(get_env())

        l.configure(config)
        ME = StellarManageEngine(logger=l, config=config)
        SU = STELLAR_UTIL.STELLAR_UTIL(logger=l, config=config, optional_data_path=args.data_volume)
        ldb = STELLAR_UTIL.local_db(ticket_table_name='me_problems', dbname='stellar.db', optional_db_dir=args.data_volume)

        _POLL_INTERVAL_ = int(config.get('stellar_polling_interval', 5)) * 60
        # _CHECKPOINT_FILENAME_ = "{}/{}".format(SU.get_script_path(), config.get('checkpoint_file', 'cases_checkpoint'))
        _CHECKPOINT_FILENAME_ = config.get('checkpoint_file', 'cases_checkpoint')
        _ME_SYNC_ = config.get('me_problem_sync', False)
        _TENANT_FILTER_ = config.get('tenant_filter', [])
        # _ME_EMAIL_DOMAIN_ = config.get('manage_engine_email_domain', '')
        # _STELLAR_EMAIL_DOMAIN_ = config.get('stellar_email_domain', '')
        _ME_STELLAR_EMAIL_MAP_ = config.get('manage_engine_stellar_email_map', {})
        _SYNC_RETRY_LIMIT_ = int(config.get('sync_retry_limit', 1))
        _DRY_RUN_ = config.get('DRY_RUN', 0)

        ''' todo: make a seperate script for init token'''
        ''' init for first run to obtain the refresh token '''
        ''' the refresh token returned should then be added to the config file '''
        if args.TOKEN_INIT:
            ''' used only once to obtain the refresh token '''
            l.info("Obtaining refresh token ...")
            l.info("This only needs to be done once. Once obtained, copy the refresh_token to the config.")
            token = ME.get_refresh_token()
            l.info("Obtained refresh token: [{}]".format(token))
            exit(0)

        #######################################
        ''' testing start '''
        ''' testing end '''
        #######################################

        if _DRY_RUN_:
            l.info("DRY RUN specified - making no changes")

        ''' main loop '''
        l.send_to_slack("Guardian ME Integration", error_msg="None", message="Starting manage engine")
        _API_USER_ID_ = SU.get_API_user_id()
        while True:

            ts_start_of_loop = time()

            ''' start of sync from ME to Stellar '''
            if _ME_SYNC_:
                open_tickets = ldb.get_open_tickets()
                open_ticket_cnt = 0
                for open_ticket in open_tickets:
                    open_ticket_cnt += 1
                    rt_ticket_number = open_ticket.get('remote_ticket_id', '')
                    rt_ticket_last_modified = open_ticket.get('remote_ticket_last_modified', '')
                    stellar_case_id = open_ticket.get('stellar_case_id', '')
                    stellar_case_number = open_ticket.get('stellar_case_number', '')
                    # repurpose the state field to include a retry count in case of error (e.g. 'retry:2')
                    sync_retry_cnt = 0
                    sync_state = str(open_ticket.get('state', '')).split(":")
                    if isinstance(sync_state, list) and sync_state[0] == "retry":
                        sync_retry_cnt = int(sync_state[1])
                    l.info("Checking remote ticket: [{}] me ticket:[{}] | stellar case: [{}]".format(open_ticket_cnt, rt_ticket_number, stellar_case_id))
                    if _DRY_RUN_:
                        continue
                    me_request = ME.get_request(rt_ticket_number)
                    if 'error' in me_request:
                        sync_retry_cnt += 1
                        if _SYNC_RETRY_LIMIT_ > 0 and sync_retry_cnt >= _SYNC_RETRY_LIMIT_:
                            ''' close db for this request so that we stop trying to get invalid tickets '''
                            ldb.close_ticket_linkage(stellar_case_id=stellar_case_id)
                            r_note_string = "ME get ticket retry count exceeded: {} | closing sync | {}".format(sync_retry_cnt,
                                                                                               me_request)
                            SU.update_stellar_case_comment(case_id=stellar_case_id, case_comment=r_note_string)
                            SU.update_stellar_case_tag(case_id=stellar_case_id, update_tag="sync_broken")
                            l.error(r_note_string)
                        else:
                            sync_state = "retry:{}".format(sync_retry_cnt)
                            ldb.update_sync_state(stellar_case_id=stellar_case_id, state=sync_state)
                            r_note_string = "ME get ticket retry count: {} | {}".format(sync_retry_cnt,
                                                                                               me_request)
                            SU.update_stellar_case_comment(case_id=stellar_case_id, case_comment=r_note_string)
                            l.warn(r_note_string)
                        continue

                    # check last modified ts against the one we have in our local db
                    last_modified_ts = int(me_request.get('last_updated_time', {}).get('value', 0))
                    l.debug("Remote ticket: [{}] ts: [{}] | Stellar Case: [{}] | DB last modified ts: [{}]".format(
                        rt_ticket_number, last_modified_ts, stellar_case_id, rt_ticket_last_modified))
                    if last_modified_ts > rt_ticket_last_modified:
                        l.info("Remote ticket [{}] has been modified since last check - syncing notes, technician and status".format(rt_ticket_number))

                        ''' check for new notes '''
                        l.info("Checking for notes for ME ticket: [{}]".format(rt_ticket_number))
                        if me_request['has_notes']:
                            r_notes = ME.get_request_notes(rt_ticket_number)
                            r_note_strings = get_note_text(r_notes, rt_ticket_last_modified)
                            for r_note_string in r_note_strings:
                                l.info("Updating stellar case with comment: [{}] [{}]".format(stellar_case_id, r_note_string))
                                SU.update_stellar_case_comment(case_id=stellar_case_id, case_comment=r_note_string)
                                ldb.update_remote_ticket_timestamp(stellar_case_id=stellar_case_id,
                                                                   rt_ticket_ts=last_modified_ts)

                        ''' check ME technician and assign to stellar case '''
                        l.info("Checking for assignee for ME ticket: [{}]".format(rt_ticket_number))
                        try:
                            b_update_db = False
                            stellar_case_assignee = SU.get_stellar_case_assignee(stellar_case_id)
                            me_ticket_technician = me_request.get('technician', {})
                            ''' handle unassignments '''
                            if me_ticket_technician is None and not stellar_case_assignee == 'Unassigned':
                                l.info("Changing stellar case assignee to: [{}]".format('Unassigned'))
                                r = SU.update_stellar_case_assignee(case_id=stellar_case_id, case_assignee='Unassigned')
                                b_update_db = True
                            else:
                                me_ticket_technician = me_request.get('technician', {}).get('email_id', '')
                                me_ticket_technician = map_email_domains(me_ticket_technician)
                                if me_ticket_technician and (me_ticket_technician != stellar_case_assignee):
                                    l.info("Changing stellar case assignee to: [{}]".format(me_ticket_technician))
                                    r = SU.update_stellar_case_assignee(case_id=stellar_case_id, case_assignee=me_ticket_technician)
                                    if is_json(r) and 'data' in r:
                                        ''' could add more validation here if i wanted since the return object contains the new assignee's name '''
                                        l.debug("Stellar case successfully assigned to: [{}]".format(me_ticket_technician))
                                    else:
                                        ''' some problem with assignee - usually the user doesn't exist in stellar '''
                                        l.error("Problem with stellar case assignment: [{}]".format(r))
                                        ''' add a comment to the stellar case '''
                                        case_comment = "Attempted to assign the case to: [{}] but there was a problem: [{}]".format(me_ticket_technician, r)
                                        SU.update_stellar_case_comment(case_id=stellar_case_id, case_comment=case_comment)
                                ''' either success or failure - update the local db timestamp '''
                                b_update_db = True
                            if b_update_db:
                                ldb.update_remote_ticket_timestamp(stellar_case_id=stellar_case_id, rt_ticket_ts=last_modified_ts)
                        except Exception as e:
                            l.error("Problem checking manage engine technician assignment: [stellar case: [{}] | manage engine id: [{}] | error: [{}]".format(stellar_case_id, rt_ticket_number, e))

                        ''' check status '''
                        l.debug("Getting status for ME ticket: [{}]".format(rt_ticket_number))
                        me_status = check_status(me_request)
                        comment_str = me_status.get('comment', '')
                        me_state = int(me_status.get('state', 0))
                        if me_state == 1:
                            # resolved - add comment to stellar case
                            # 20250311 update - close the stellar case here too
                            l.info("ME request is in a resolved state - closing stellar case and adding comment: [{}] [{}]".format(stellar_case_id, comment_str))
                            comment_str = "ME request ticket resolved with note: {}".format(comment_str)
                            ''' changes made to support updated API capabilities - 20250710.000'''
                            SU.update_stellar_case_comment(case_id=stellar_case_id, case_comment=comment_str)
                            SU.resolve_stellar_case(case_id=stellar_case_id)
                            ldb.close_ticket_linkage(stellar_case_id=stellar_case_id)
                        elif me_state == 2:
                            # closed - add comment and close stellar case
                            l.info("ME request is in a closed state - closing stellar case and adding comment: [{}] [{}]".format(stellar_case_id, comment_str))
                            comment_str = "ME request ticket closed with note: {}".format(comment_str)
                            SU.update_stellar_case_comment(case_id=stellar_case_id, case_comment=comment_str)
                            SU.resolve_stellar_case(case_id=stellar_case_id)
                            ldb.close_ticket_linkage(stellar_case_id=stellar_case_id)
                    else:
                        l.debug("Request ticket not modified since last update: [{}]".format(rt_ticket_last_modified))

                l.info("Processed sync'd tickets: [{}]".format(open_ticket_cnt))

            ''' end of sync from ME to Stellar  '''
            ''' ------------------------------- '''

            ''' -------------------------------  '''
            ''' start of sync from Stellar to ME '''

            ''' refresh customers for each interation '''
            ME.get_customers()

            ''' get all cases since last checkpoint '''
            NEW_CHECKPOINT_TS = int(time() * 1000)
            CHECKPOINT_TS = int(SU.checkpoint_read(filepath=_CHECKPOINT_FILENAME_))

            cases = SU.get_stellar_cases(from_ts=CHECKPOINT_TS, use_modified_at=True)
            for case in cases.get('cases', {}):
                stellar_case_id = case.get("_id")
                stellar_case_number = case.get('ticket_id')
                stellar_case_last_modified_by = case.get('modified_by_name', '')
                l.info("Found stellar case: [{}] number: [{}]".format(stellar_case_id, stellar_case_number))
                if _DRY_RUN_:
                    continue
                ticket_linkage = ldb.get_ticket_linkage(stellar_case_id=stellar_case_id)
                if ticket_linkage:
                    ''' a previous sync exists between stellar and manage engine'''

                    ''' if this case was last modified by the API user, most likely can skip to prevent recursive updates '''
                    if stellar_case_last_modified_by == SU.stellar_fb_user:
                        l.info("Stellar case last modified by API user - skipping to prevent recursive updates")
                        continue

                    rt_ticket_number = ticket_linkage.get('remote_ticket_id', '')
                    rt_ticket_last_modified = ticket_linkage.get('remote_ticket_last_modified', '')

                    stellar_case_status = case.get('status', 'New')
                    stellar_case_tags = case.get('tags', [])
                    stellar_case_score = case.get('score', 0)

                    ''' is this a score update? '''
                    latest_case_score = SU.get_latest_case_score(stellar_case_id)
                    latest_case_score_ts = latest_case_score.get('timestamp', 0)
                    if latest_case_score_ts >= CHECKPOINT_TS:

                        ''' the case score has been updated since last checked '''
                        l.debug("Stellar case score update - updating priority and adding note: Stellar Case ID: [{}] | Ticket Number: [{}] | ME request id: [{}]".format(stellar_case_id, stellar_case_number, rt_ticket_number))

                        ''' get the full list of formated alerts to populate into a note '''
                        latest_case_alerts = SU.get_case_alerts(stellar_case_id, return_only_alert_names=True)
                        latest_case_alerts = ME.format_nested_list(latest_case_alerts)

                        ''' grab the reason the score was change - if the reason exists '''
                        score_change_reasons = latest_case_score.get('reasons', [])
                        score_change_reason = "{}<br/><br/><b>This is the full list of alerts currently associated with this case:</b><br/>"
                        if score_change_reasons:
                            score_change_reason = score_change_reason.format(score_change_reasons[0].get('reason', ''))

                        ''' populate and format the final note to be added '''
                        note_text = "<b>Stellar Case Score has change to: {}<br/><br/>Reason:</b> {}{}".format(stellar_case_score, score_change_reason, latest_case_alerts)

                        ''' add the note and update the score '''
                        ME.create_note(request_id=rt_ticket_number, note_text=note_text)
                        ME.update_score(request_id=rt_ticket_number, case_score=stellar_case_score)

                        ''' update the local db - using the case score timestamp to prevent the me request from recursive updates back to stellar '''
                        ldb.update_remote_ticket_timestamp(stellar_case_id=stellar_case_id, rt_ticket_ts=latest_case_score_ts)

                    ''' comments added? '''
                    stellar_case_comments = SU.get_case_comments(case_id=stellar_case_id)
                    for stellar_case_comment in stellar_case_comments:
                        comment_ts = int(stellar_case_comment.get('created_at', 0))
                        comment_text = stellar_case_comment.get('comment', '')
                        comment_user = stellar_case_comment.get('user')

                        if comment_ts > CHECKPOINT_TS:
                            ''' ignore comments from the API user '''
                            if not comment_user == _API_USER_ID_:
                                note_text = "<b>Stellar case comment added:</b><br/><br/>{}".format(comment_text)
                                ME.create_note(request_id=rt_ticket_number, note_text=note_text)
                                ldb.update_remote_ticket_timestamp(stellar_case_id=stellar_case_id, rt_ticket_ts=comment_ts)

                    ''' todo: update technician based on stellar assignee '''
                    ''' need to know if they already do not match and if the stellar assignee is the placeholder '''

                    ''' case closed? '''
                    if stellar_case_status in ['Resolved', 'Cancelled']:
                        l.info("Stellar case status: [{}] - therefore resolving ME request ticket: [{}]".format(stellar_case_status, rt_ticket_number))
                        ME.resolve_request(request_id=rt_ticket_number, case_status=stellar_case_status)
                        # SU.close_case_alerts(case_id=stellar_case_id)
                        ldb.close_ticket_linkage(stellar_case_id=stellar_case_id)

                else:
                    """ this is a new instance - create new ticket and insert linkage into local database """
                    l.debug("Stellar case is new and needs to be sync'd to ME: [{}] number: [{}]".format(stellar_case_id, stellar_case_number))
                    case_name = case.get('name', '')
                    case_summary = SU.get_case_summary(case_id=stellar_case_id)
                    case_observables = SU.get_case_observables(case_id=stellar_case_id)
                    case_observables = ME.format_nested_json(case_observables)
                    case_score = case.get('score', 1)
                    stellar_tenant_name = case.get('tenant_name', '')
                    ''' support tenant filter '''
                    if _TENANT_FILTER_ and not stellar_tenant_name in _TENANT_FILTER_:
                        l.info("Case [{}: {}] for tenant: [{}] does not match tenant filter and will be skipped".format(stellar_case_number, case_name, stellar_tenant_name))
                        continue
                    stellar_tenant_id = case.get('cust_id', '')
                    case_last_modified = case.get('modified_at', 0)
                    event_names = SU.get_case_alerts(stellar_case_id, return_only_alert_names=True)
                    event_names = ME.format_nested_list(event_names)
                    stellar_url = SU.make_stellar_case_url(stellar_case_id)
                    case_description = format_case_description(case_name, stellar_tenant_name, case_summary, case_score, case_observables, event_names, stellar_url)
                    me_return = ME.create_request(summary=case_name, description=case_description, case_score=case_score, tenant_name=stellar_tenant_name)
                    me_id = me_return.get('id', '')
                    me_url = ME.get_me_url(me_id)
                    if me_id:
                        # last_modified_ts = int(me_return.get('last_updated_time', {}).get('value', 0))
                        # changing to created_time so as to catch autoassignment issues that happen right away
                        # which is causing us to miss putting the assignee back into stellar
                        last_modified_ts = int(me_return.get('created_time', {}).get('value', 0))
                        ldb.put_ticket_linkage(stellar_case_id=stellar_case_id, stellar_case_number=stellar_case_number, remote_ticket_id=me_id, remote_ticket_last_modified=last_modified_ts)
                        stellar_case_comment = "Manage Engine Request created: id: [{}] | url: {}".format(me_id, me_url)
                        l.info(stellar_case_comment)
                        SU.update_stellar_case(case_id=stellar_case_id, case_comment=stellar_case_comment)
                    else:
                        l.error("Problem creating manage engine request ticket for stellar case: [{}] - no ID returned".format(stellar_case_id))
                        l.send_to_slack(source_dev="Guardian integration (mod_02)", error_msg="Error creating ME ticket", message="Problem creating manage engine request ticket for stellar case: [{}] - no ID returned".format(stellar_case_id))

            ''' moving the checkpoint write to here - this way, if there is an error, we do not skip over a 5 minute block'''
            SU.checkpoint_write(filepath=_CHECKPOINT_FILENAME_, val=NEW_CHECKPOINT_TS)

            ts_loop_duration = round(time() -  ts_start_of_loop, 3)
            l.send_to_webhook_async({"message": "completed interation loop", "duration": ts_loop_duration})
            if _POLL_INTERVAL_ > ts_loop_duration:
                ts_sleep_time = _POLL_INTERVAL_ - ts_loop_duration
                l.info("Process loop duration took {}s - sleeping: {}s".format(ts_loop_duration, ts_sleep_time), send_to_webhook=False)
                sleep(ts_sleep_time)
            else:
                l.warning("Process loop duration took {}s - which is greater than sleep time - staying awake to catch up".format(ts_loop_duration), send_to_webhook=False)

    except Exception as e:
        l.critical("Fatal Error - {}".format(traceback.format_exc()))
        l.send_to_slack(source_dev="{}".format(config.get('slack_source_tag', 'me-sync')), error_msg="Critical", message="{}".format(traceback.format_exc()))
        exit(1)


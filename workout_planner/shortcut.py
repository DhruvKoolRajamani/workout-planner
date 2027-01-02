"""Builds the iPhone Shortcut that sends Apple Health data, so nobody has to tap it together.

A Mac has to sign the file before an iPhone takes it. It holds no key: whoever adds it is asked for theirs.
"""
import plistlib
from uuid import NAMESPACE_URL, uuid5

NAME = "Planner Health"
DAYS = 14
# (heading, name inside Shortcuts, unit, how). Shortcuts' own names differ from the Health app's, and a wrong one turns into Steps or finds nothing. Shortcuts stops at the first kind without any data, so each group is sent before the next
# is read, and what a phone is likely to lack comes last. Sleep and HRV go together: HRV counts while asleep.
GROUPS = (
    (("resting_hr", "Resting Heart Rate", "count/min", "all"), ("steps", "Steps", "count", "day"), ("active_energy", "Active Calories", "kcal", "day")),
    (("sleep", "Sleep", None, "all"), ("hrv", "Heart Rate Variability", "ms", "all")),
    (("exercise", "Exercise Time", "min", "day"),),
    (("respiration", "Respiratory Rate", "count/min", "all"),),
    (("vo2max", "Cardio Fitness", None, "last"),),
    (("walking_hr", "Walking Heart Rate Average", "count/min", "all"),),
    (("weight", "Body Mass", None, "last"),),
    (("oxygen", "Oxygen Saturation", "%", "all"),))
SLOT = "\ufffc"                                  # stands for a variable inside a text
ISO = "yyyy-MM-dd'T'HH:mm:ssZZZZZ"


def _id(name):
    return str(uuid5(NAMESPACE_URL, "workout-planner/" + name)).upper()


def text(*parts):
    """A text with variables in it: strings as they are, dictionaries as variables."""
    string, at = "", {}
    for p in parts:
        if isinstance(p, dict):
            at[f"{{{len(string)}, 1}}"] = p
            p = SLOT
        string += p
    return {"Value": {"string": string, "attachmentsByRange": at}, "WFSerializationType": "WFTextTokenString"}


def output(name, label):
    return {"Type": "ActionOutput", "OutputUUID": _id(name), "OutputName": label}


def of_item(prop):
    """A property of the sample the loop is at; dates with the time and its zone."""
    more = [{"Type": "WFPropertyVariableAggrandizement", "PropertyName": prop}]
    if "Date" in prop:
        more.append({"Type": "WFDateFormatVariableAggrandizement", "WFDateFormatStyle": "Custom", "WFDateFormat": ISO})
    return {"Type": "Variable", "VariableName": "Repeat Item", "Aggrandizements": more}


def here(prop):
    return output("location", "Current Location") | {"Aggrandizements": [{"Type": "WFPropertyVariableAggrandizement", "PropertyName": prop}]}


NOW = {"Type": "CurrentDate", "Aggrandizements": [{"Type": "WFDateFormatVariableAggrandizement", "WFDateFormatStyle": "Custom", "WFDateFormat": ISO}]}


def fields(**values):
    return {"Value": {"WFDictionaryFieldValueItems": [{"WFItemType": 0, "WFKey": text(k), "WFValue": v} for k, v in values.items()]},
            "WFSerializationType": "WFDictionaryFieldValue"}


def action(name, **params):
    return {"WFWorkflowActionIdentifier": "is.workflow.actions." + name, "WFWorkflowActionParameters": params}


def find(kind, name, unit, how):
    wanted = [{"Property": "Type", "Operator": 4, "Removable": False,
               "Values": {"Enumeration": {"Value": name, "WFSerializationType": "WFStringSubstitutableState"}}}]
    if how != "last":
        wanted.append({"Property": "Start Date", "Operator": 1001, "Removable": True, "Values": {"Unit": 16, "Number": DAYS}})
    more = {"day": {"WFHKSampleFilteringGroupBy": "Day", "WFHKSampleFilteringFillMissing": False},
            "last": {"WFContentItemSortProperty": "Start Date", "WFContentItemSortOrder": "Latest First",
                     "WFContentItemLimitEnabled": True, "WFContentItemLimitNumber": 1.0}}.get(how, {})
    if unit:
        more["WFHKSampleFilteringUnit"] = unit
    return action("filter.health.quantity", UUID=_id(kind), CustomOutputName=kind, WFContentItemFilter={
        "Value": {"WFActionParameterFilterPrefix": 1, "WFContentPredicateBoundedDate": False, "WFActionParameterFilterTemplates": wanted},
        "WFSerializationType": "WFContentPredicateTableTemplate"}, **more)


def lines(kind, name, unit, how):
    """Find the samples and write one line for each: start | (end |) value."""
    attach = lambda v: {"Value": v, "WFSerializationType": "WFTextTokenAttachment"}
    row = [of_item("Start Date"), " | ", *([of_item("End Date"), " | "] if kind == "sleep" else []), of_item("Value")]
    return [find(kind, name, unit, how),
            action("repeat.each", GroupingIdentifier=_id(kind + "-loop"), WFControlFlowMode=0, WFInput=attach(output(kind, kind))),
            action("gettext", UUID=_id(kind + "-row"), WFTextActionText=text(*row)),
            action("repeat.each", GroupingIdentifier=_id(kind + "-loop"), WFControlFlowMode=2, UUID=_id(kind + "-rows")),
            action("text.combine", UUID=_id(kind + "-text"), WFTextSeparator="New Lines", text=attach(output(kind + "-rows", "Repeat Results")))]


def build(send_to):
    """The Shortcut as a dictionary. It sends and opens nothing, so it can run unseen."""
    acts = [action("comment", WFCommentActionText="Sends your Apple Health data to the workout planner."),
            action("gettext", UUID=_id("key"), CustomOutputName="Planner key", WFTextActionText="")]
    for n, group in enumerate((*GROUPS, None)):
        body = []
        for kind in group or ():
            acts += lines(*kind)
            body += [f"{kind[0]}\n", output(kind[0] + "-text", "Combined Text"), "\n"]
        if not group:                            # last, as the Shortcut stops here on a phone that does not allow it
            acts.append(action("getcurrentlocation", UUID=_id("location")))
            body = ["location\n", NOW, " | ", here("Latitude"), " | ", here("Longitude")]
        acts += [action("gettext", UUID=_id(f"body-{n}"), WFTextActionText=text(*body)),
                 action("downloadurl", UUID=_id(f"send-{n}"), WFURL=send_to, WFHTTPMethod="POST", ShowHeaders=True, WFHTTPBodyType="JSON",
                        WFHTTPHeaders=fields(Authorization=text("Bearer ", output("key", "Planner key"))),
                        WFJSONValues=fields(data=text(output(f"body-{n}", "Text"))))]
    return {"WFWorkflowMinimumClientVersion": 900, "WFWorkflowMinimumClientVersionString": "900", "WFWorkflowClientVersion": "1146.14",
            "WFWorkflowIcon": {"WFWorkflowIconStartColor": 4292093695, "WFWorkflowIconGlyphNumber": 59511},
            "WFWorkflowImportQuestions": [{"ActionIndex": 1, "Category": "Parameter", "ParameterKey": "WFTextActionText", "DefaultValue": "",
                                           "Text": "Paste your key from the planner: Settings, Apple Health, Create key."}],
            "WFWorkflowInputContentItemClasses": [], "WFWorkflowOutputContentItemClasses": [], "WFWorkflowTypes": [], "WFQuickActionSurfaces": [],
            "WFWorkflowHasShortcutInputVariables": False, "WFWorkflowActions": acts}


def file(send_to):
    return plistlib.dumps(build(send_to), fmt=plistlib.FMT_BINARY)

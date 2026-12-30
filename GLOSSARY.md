# ESRI Exporter

Turns WSDOT crash data into a SQL file that is later loaded into CrashMap.

## Language

**Export**:
One attempt to turn WSDOT's data for an **export request** into a **SQL file**.
It either succeeds or fails.
_Avoid_: run, fetch (that is only the call to WSDOT), import

**Export request**:
The **mode** and **date range** chosen for one **export**.
_Avoid_: request on its own, query

**Mode**:
Which WSDOT injury report the data comes from: Pedestrian or Bicyclist.
_Avoid_: type, color mode (light or dark)

**Date range**:
The first and last crash dates asked for, both included.
_Avoid_: period

**Record**:
One entry in WSDOT's data. Several records can describe the same crash.
_Avoid_: crash, row

**SQL file**:
What a successful **export** gives: statements that add its **records** to
CrashMap or update the rows already there; a Bicyclist record never replaces a
Pedestrian one.
_Avoid_: export, result

**Result**:
The outcome of the latest **export**: a **SQL file** or an error.
_Avoid_: output, file

**Log**:
The **exports** made since the page was opened, newest first.
_Avoid_: history, recent runs

**Import**:
Loading a **SQL file** into CrashMap, which happens outside this app.
_Avoid_: export, upload

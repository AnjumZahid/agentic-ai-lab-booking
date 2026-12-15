"""Private MCP server: read live lab data and confirm explicit booking requests."""
import os, uuid
from fastmcp import FastMCP
from fastapi import HTTPException
from backend.db_table import init_db
from backend.crud_backend import Booking, get_all_tests
from backend.booking_service import availability, save

mcp=FastMCP('LabFlow Operations')

# @mcp.tool()
# def list_lab_tests() -> list[dict]:
#     """Return current laboratory tests, prices and identifiers from the live catalogue."""
#     return get_all_tests()

@mcp.tool()
def list_lab_tests() -> list[dict]:
    """
    Return current laboratory tests, prices and identifiers.

    requires_doctor:
        1 = Requires a doctor to perform or supervise the test.
        0 = Can be performed by qualified laboratory staff.

    This field represents doctor availability,
    not a prescription or referral requirement.
    """
    return get_all_tests()

@mcp.tool()
def check_available_slots(test_id: str, booking_date: str) -> dict:
    """Check current appointment windows for an exact catalogue test ID and ISO date."""
    try: return {'test_id':test_id,'booking_date':booking_date,'slots':availability(test_id,booking_date)}
    except HTTPException as e: return {'error':e.detail}

@mcp.tool()
def confirm_booking(test_id: str, window_id: str, booking_date: str, patient_name: str, patient_mobile: str, request_id: str, doctor_id: str | None = None) -> dict:
    """Commit an appointment after explicit confirmation in the application UI. Not exposed to the language model."""
    try:
        uuid.UUID(request_id)
        return save(Booking(test_id=test_id,window_id=window_id,booking_date=booking_date,patient_name=patient_name,patient_mobile=patient_mobile,doctor_id=doctor_id),request_id=request_id)
    except HTTPException as e: return {'error':e.detail,'status':e.status_code}
    except ValueError: return {'error':'Invalid booking request','status':400}

if __name__=='__main__':
    init_db()
    mcp.run(transport='streamable-http',host='127.0.0.1',port=int(os.getenv('MCP_PORT','8005')))

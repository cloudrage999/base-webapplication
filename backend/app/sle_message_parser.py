"""
SLE Message Parser - FULLY RECURSIVE with REPETITIVE FIELDS Support
Supports UNLIMITED nesting depth + repetitive aggregates (like underlyings in 0103/0105)
"""

from typing import Dict, List, Optional
from dataclasses import dataclass
from enum import IntEnum

class FieldType(IntEnum):
    ALPHANUMERIC = 1  # X
    NUMERIC = 2       # 9

@dataclass
class SLEFieldDefinition:
    """Define each field in SLE messages"""
    name: str
    offset: int  # Offset RELATIVE to parent aggregate start
    length: int
    field_type: FieldType
    description: str
    is_aggregate: bool = False
    aggregate_fields: Optional[List['SLEFieldDefinition']] = None
    max_occurrences: int = 1  # NEW: For repetitive fields

def is_filler(name: str) -> bool:
    return "filler" in name.lower()


class SLEMessageParser:
    """Fully recursive parser with unlimited nesting + repetitive field support.

    Filler / reserved fields ARE parsed and built like every other field (a "reserved" area sometimes carries notes or
    stray data and must not vanish). Several fillers can share one name ("Filler" x3 in one message), so a filler's key
    carries its absolute offset: "Filler@124", "Filler1@216", "Underlying[1]_Filler@310"."""

    DELIMITER = "_"

    @staticmethod
    def leaf_key(path: List[str], field: "SLEFieldDefinition", offset: int) -> str:
        name = f"{field.name}@{offset}" if is_filler(field.name) else field.name
        return SLEMessageParser.DELIMITER.join(path + [name])
    
    @staticmethod
    def parse(raw_message: str, fields: List[SLEFieldDefinition]) -> Dict[str, str]:
        """Parse raw message into flattened field dictionary"""
        result = {}
        for field in fields:
            SLEMessageParser._parse_recursive(raw_message, field, 0, result, [])
        return result

    @staticmethod
    def _parse_recursive(
        raw_message: str,
        field: SLEFieldDefinition,
        base_offset: int,
        result: Dict[str, str],
        path: List[str]
    ):
        current_offset = base_offset + field.offset
        
        # Handle repetitive fields (e.g., underlyings)
        if field.max_occurrences > 1:
            for occurrence in range(field.max_occurrences):
                occurrence_offset = current_offset + (occurrence * field.length)
                new_path = path + [f"{field.name}[{occurrence}]"]
                
                if field.is_aggregate and field.aggregate_fields:
                    for subfield in field.aggregate_fields:
                        SLEMessageParser._parse_recursive(
                            raw_message, subfield, occurrence_offset, result, new_path
                        )
                else:
                    end = occurrence_offset + field.length
                    value = raw_message[occurrence_offset:end] if len(raw_message) >= end else ""
                    key = SLEMessageParser.DELIMITER.join(new_path)
                    result[key] = value
        else:
            # Single occurrence (normal case)
            if field.is_aggregate and field.aggregate_fields:
                new_path = path + [field.name]
                for subfield in field.aggregate_fields:
                    SLEMessageParser._parse_recursive(
                        raw_message, subfield, current_offset, result, new_path
                    )
            else:
                end = current_offset + field.length
                value = raw_message[current_offset:end] if len(raw_message) >= end else ""
                key = SLEMessageParser.leaf_key(path, field, current_offset)
                result[key] = value

    @staticmethod
    def build(fields_data: Dict[str, str], fields: List[SLEFieldDefinition], total_size: int) -> str:
        """Build raw message from flattened field dictionary"""
        message_array = [' '] * total_size
        for field in fields:
            SLEMessageParser._build_recursive(fields_data, field, 0, message_array, total_size, [])
        return "".join(message_array)

    @staticmethod
    def _build_recursive(
        fields_data: Dict[str, str],
        field: SLEFieldDefinition,
        base_offset: int,
        message_array: List[str],
        total_size: int,
        path: List[str]
    ):
        current_offset = base_offset + field.offset
        
        if field.max_occurrences > 1:
            for occurrence in range(field.max_occurrences):
                occurrence_offset = current_offset + (occurrence * field.length)
                new_path = path + [f"{field.name}[{occurrence}]"]
                
                if field.is_aggregate and field.aggregate_fields:
                    for subfield in field.aggregate_fields:
                        SLEMessageParser._build_recursive(
                            fields_data, subfield, occurrence_offset, message_array, total_size, new_path
                        )
                else:
                    key = SLEMessageParser.DELIMITER.join(new_path)
                    value = fields_data.get(key, "")
                    padded_value = value.ljust(field.length)[:field.length]
                    for i, char in enumerate(padded_value):
                        pos = occurrence_offset + i
                        if pos < total_size:
                            message_array[pos] = char
        else:
            if field.is_aggregate and field.aggregate_fields:
                new_path = path + [field.name]
                for subfield in field.aggregate_fields:
                    SLEMessageParser._build_recursive(
                        fields_data, subfield, current_offset, message_array, total_size, new_path
                    )
            else:
                key = SLEMessageParser.leaf_key(path, field, current_offset)
                value = fields_data.get(key, "")
                padded_value = value.ljust(field.length)[:field.length]
                for i, char in enumerate(padded_value):
                    pos = current_offset + i
                    if pos < total_size:
                        message_array[pos] = char

# ============================================================================
# AGGREGATE DEFINITIONS
# ============================================================================

PRICE_AGGREGATE = [
    SLEFieldDefinition("IFt", 0, 1, FieldType.ALPHANUMERIC, "Decimal point locator"),
    SLEFieldDefinition("QMt", 1, 9, FieldType.NUMERIC, "Amount")
]

BIC_AGGREGATE = [
    SLEFieldDefinition("CBq", 0, 4, FieldType.ALPHANUMERIC, "Bank code"),
    SLEFieldDefinition("CPyMbr", 4, 2, FieldType.ALPHANUMERIC, "Country code"),
    SLEFieldDefinition("CVilMbr", 6, 2, FieldType.ALPHANUMERIC, "Town code"),
    SLEFieldDefinition("CSec", 8, 3, FieldType.ALPHANUMERIC, "Branch code")
]

CLEARING_DATA_AGGREGATE = [
    SLEFieldDefinition("CIdNgSai", 0, 8, FieldType.ALPHANUMERIC, "Trader ID"),
    SLEFieldDefinition("YCpteOM", 8, 1, FieldType.ALPHANUMERIC, "Order origin"),
    SLEFieldDefinition("NCptePosIptOm", 9, 16, FieldType.ALPHANUMERIC, "Client account number"),
    SLEFieldDefinition("CIdOmNg", 25, 8, FieldType.ALPHANUMERIC, "Trader Order Number"),
    SLEFieldDefinition("DHSaiOmAdf", 33, 14, FieldType.ALPHANUMERIC, "Order Entry Date Time"),
    SLEFieldDefinition("CBIC", 47, 11, FieldType.ALPHANUMERIC, "BIC code", True, BIC_AGGREGATE),
    SLEFieldDefinition("LSaiOM", 58, 18, FieldType.ALPHANUMERIC, "Free text"),
    SLEFieldDefinition("CIdMbrDestGupOm", 76, 8, FieldType.ALPHANUMERIC, "Give-up Broker ID")
]

LEG_RATIO_AGGREGATE = [
    SLEFieldDefinition("CSignKMuProdCps", 0, 1, FieldType.ALPHANUMERIC, "Component sign"),
    SLEFieldDefinition("KRaoCpsStg", 1, 4, FieldType.NUMERIC, "Leg ratio")
]

UNDERLYING_INSTRUMENT_AGGREGATE = [
    SLEFieldDefinition("CIsinProdCps", 0, 12, FieldType.ALPHANUMERIC, "Underlying ISIN"),
    SLEFieldDefinition("ARaoCps", 12, 5, FieldType.ALPHANUMERIC, "Leg ratio", True, LEG_RATIO_AGGREGATE),
    SLEFieldDefinition("PTranProdCps", 17, 10, FieldType.ALPHANUMERIC, "Underlying price", True, PRICE_AGGREGATE),
    SLEFieldDefinition("NTranKLProdCps", 27, 8, FieldType.NUMERIC, "Underlying trade number")
]

# ============================================================================
# NSC MESSAGE CLASSES
# ============================================================================

class SLE0001_0002:
    """SLE-0001/0002 Order Entry/Modification (227-311 bytes)"""
    MIN_SIZE = 227
    MAX_SIZE = 311
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal subscriber reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0001/0002)"),
        SLEFieldDefinition("DSaiOM", 20, 8, FieldType.NUMERIC, "Order entry date"),
        SLEFieldDefinition("NSeqOM", 28, 6, FieldType.NUMERIC, "Host Order Number"),
        SLEFieldDefinition("CValISIN", 34, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("ISensOM", 46, 1, FieldType.ALPHANUMERIC, "Order side (A/V/2)"),
        SLEFieldDefinition("QTitTotOM", 47, 12, FieldType.NUMERIC, "Order total quantity"),
        SLEFieldDefinition("YPLimSaiOM", 59, 1, FieldType.ALPHANUMERIC, "Order type (L/O/K/S/M)"),
        SLEFieldDefinition("PLimSaiOM", 60, 10, FieldType.ALPHANUMERIC, "Price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("YValiOmNSC", 70, 1, FieldType.ALPHANUMERIC, "Validity type (J/D/F/E/S/R)"),
        SLEFieldDefinition("DValiOM", 71, 8, FieldType.NUMERIC, "Validity date"),
        SLEFieldDefinition("QTitMinOM", 79, 12, FieldType.NUMERIC, "Minimum quantity"),
        SLEFieldDefinition("QTitDvlOM", 91, 12, FieldType.NUMERIC, "Disclosed quantity"),
        SLEFieldDefinition("CIdAdfEmet", 103, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("YOM", 111, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("ICfmOM", 112, 1, FieldType.NUMERIC, "Confirmation flag (0/1)"),
        SLEFieldDefinition("IOMTrtPov", 113, 1, FieldType.NUMERIC, "Pre-opening flag"),
        SLEFieldDefinition("PDchOmStop", 114, 10, FieldType.ALPHANUMERIC, "Stop trigger price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("Filler1", 124, 6, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("QRestModAtd", 130, 12, FieldType.NUMERIC, "Expected remaining quantity"),
        SLEFieldDefinition("Filler2", 142, 1, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("AdonCompOmAplKL", 143, 84, FieldType.ALPHANUMERIC, "Clearing data", True, CLEARING_DATA_AGGREGATE),
    ]

class SLE0003:
    """SLE-0003 Order Cancellation (55 bytes)"""
    SIZE = 55
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0003)"),
        SLEFieldDefinition("DSaiOM", 20, 8, FieldType.NUMERIC, "Order entry date"),
        SLEFieldDefinition("NSeqOM", 28, 6, FieldType.NUMERIC, "Host Order Number"),
        SLEFieldDefinition("CIdAdfEmet", 34, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("CValISIN", 42, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("ISensOM", 54, 1, FieldType.ALPHANUMERIC, "Order side"),
    ]

# ============================================================================
# CROSS ORDER SUPPORT (2026-07)
# ============================================================================
# ISensOM = '2' marks a cross order: one broker matching a buy side against a
# sell side of the same order. Wire size is 673 bytes vs 589 for a plain A/V
# order — a difference of exactly 84 bytes, which is CLEARING_DATA_AGGREGATE
# repeated a second time for the sell side. This lines up exactly with
# SLE0001_0002's existing MAX_SIZE=311 vs MIN_SIZE=227 (also an 84-byte gap)
# — the format already anticipated this, it just wasn't being parsed/exposed.
#
# These are the same 11 leaf fields as CLEARING_DATA_AGGREGATE (counting
# CBIC's 4 sub-fields individually instead of as one aggregate), flattened
# and suffixed with "_cross", positioned at absolute offset 227 (right after
# the first, buy-side clearing block ends) through 311 (= MAX_SIZE).
CROSS_ORDER_SIDE_FIELDS = [
    SLEFieldDefinition("CIdNgSai_cross",       227, 8,  FieldType.ALPHANUMERIC, "Trader ID (sell side)"),
    SLEFieldDefinition("YCpteOM_cross",        235, 1,  FieldType.ALPHANUMERIC, "Order origin (sell side)"),
    SLEFieldDefinition("NCptePosIptOm_cross",  236, 16, FieldType.ALPHANUMERIC, "Client account number (sell side)"),
    SLEFieldDefinition("CIdOmNg_cross",        252, 8,  FieldType.ALPHANUMERIC, "Trader Order Number (sell side)"),
    SLEFieldDefinition("DHSaiOmAdf_cross",     260, 14, FieldType.ALPHANUMERIC, "Order Entry Date Time (sell side)"),
    SLEFieldDefinition("CBq_cross",            274, 4,  FieldType.ALPHANUMERIC, "Bank code (sell side)"),
    SLEFieldDefinition("CPyMbr_cross",         278, 2,  FieldType.ALPHANUMERIC, "Country code (sell side)"),
    SLEFieldDefinition("CVilMbr_cross",        280, 2,  FieldType.ALPHANUMERIC, "Town code (sell side)"),
    SLEFieldDefinition("CSec_cross",           282, 3,  FieldType.ALPHANUMERIC, "Branch code (sell side)"),
    SLEFieldDefinition("LSaiOM_cross",         285, 18, FieldType.ALPHANUMERIC, "Free text (sell side)"),
    SLEFieldDefinition("CIdMbrDestGupOm_cross", 303, 8, FieldType.ALPHANUMERIC, "Give-up Broker ID (sell side)"),
]

# Combined field list used when we already know (from message length) that
# this is a cross order — kept separate from SLE0001_0002.FIELDS itself so
# a normal A/V order's parse never spuriously shows 11 blank "_cross" fields.
SLE0001_0002_FIELDS_WITH_CROSS = SLE0001_0002.FIELDS + CROSS_ORDER_SIDE_FIELDS

def is_cross_order_length(message_type: str, raw_message_length: int) -> bool:
    """True if this 0001/0002 message is long enough to contain the second
    (sell-side) clearing block .it's a cross order (ISensOM='2')."""
    return message_type in ("0001", "0002") and raw_message_length >= SLE0001_0002.MAX_SIZE

class SLE0065:
    """SLE-0065 Global Order Cancellation (56 bytes)"""
    SIZE = 56
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0065)"),
        SLEFieldDefinition("CIdAdfEmet", 20, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("CIdGrc", 28, 2, FieldType.ALPHANUMERIC, "Group ID"),
        SLEFieldDefinition("CValISIN", 30, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("ISensOM", 42, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("YCpteOM", 43, 1, FieldType.ALPHANUMERIC, "Order origin"),
        SLEFieldDefinition("YOM", 44, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("CIdItf", 45, 11, FieldType.ALPHANUMERIC, "Trader interface ID"),
    ]

class SLE0100:
    """SLE-0100 Trade Cancellation Notice (118 bytes)"""
    SIZE = 118
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0100)"),
        SLEFieldDefinition("DSeaBsEven", 20, 8, FieldType.ALPHANUMERIC, "Trading session date"),
        SLEFieldDefinition("CValISIN", 28, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("DSaiOM", 40, 8, FieldType.NUMERIC, "Order entry date"),
        SLEFieldDefinition("NSeqOM", 48, 6, FieldType.NUMERIC, "Host Order Number"),
        SLEFieldDefinition("PTran", 54, 10, FieldType.ALPHANUMERIC, "Trade price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("QTitTran", 64, 12, FieldType.NUMERIC, "Traded quantity"),
        SLEFieldDefinition("HTRAN", 76, 6, FieldType.NUMERIC, "Trade time"),
        SLEFieldDefinition("NMsgRepoN", 82, 6, FieldType.NUMERIC, "Response Sequence Number"),
        SLEFieldDefinition("HMsgRepoN", 88, 6, FieldType.ALPHANUMERIC, "Response time"),
        SLEFieldDefinition("CIdAdfCie", 94, 8, FieldType.ALPHANUMERIC, "Counterpart Broker ID"),
        SLEFieldDefinition("NTran", 102, 7, FieldType.NUMERIC, "Trade number"),
        SLEFieldDefinition("ISensOM", 109, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("NTranKL", 110, 8, FieldType.NUMERIC, "TRS Trade Number"),
    ]

class SLE0101_0102:
    """SLE-0101/0102 Group State Change/Interruption (52 bytes)"""
    SIZE = 52
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0101/0102)"),
        SLEFieldDefinition("CIdGrc", 20, 2, FieldType.ALPHANUMERIC, "Group ID"),
        SLEFieldDefinition("CEtaGrc", 22, 1, FieldType.ALPHANUMERIC, "Group state"),
        SLEFieldDefinition("DSeaBs", 23, 8, FieldType.ALPHANUMERIC, "Trading date"),
        SLEFieldDefinition("HSeaBs", 31, 6, FieldType.ALPHANUMERIC, "Trading time"),
        SLEFieldDefinition("DHEmisMsgSpi", 37, 14, FieldType.ALPHANUMERIC, "Transmission datetime"),
        SLEFieldDefinition("IClGrc", 51, 1, FieldType.ALPHANUMERIC, "Closing indicator"),
    ]

class SLE0103:
    """SLE-0103 Trade Creation Notice (202-1602 bytes) - WITH REPETITIVE UNDERLYINGS"""
    MIN_SIZE = 202
    MAX_SIZE = 1602
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0103)"),
        SLEFieldDefinition("DSeaBs", 20, 8, FieldType.ALPHANUMERIC, "Trading date"),
        SLEFieldDefinition("CValISIN", 28, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("PTran", 40, 10, FieldType.ALPHANUMERIC, "Trade price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("QTitTran", 50, 12, FieldType.NUMERIC, "Traded quantity"),
        SLEFieldDefinition("DHTran", 62, 14, FieldType.ALPHANUMERIC, "Trade datetime"),
        SLEFieldDefinition("ISensOM", 76, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("CIdAdfCie", 77, 8, FieldType.ALPHANUMERIC, "Counterpart Broker ID"),
        SLEFieldDefinition("YCpteOMCie", 85, 1, FieldType.ALPHANUMERIC, "Counterpart order origin"),
        SLEFieldDefinition("YOM", 86, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("NMsgRepoN", 87, 6, FieldType.NUMERIC, "Response Sequence Number"),
        SLEFieldDefinition("HMsgRepoN", 93, 6, FieldType.ALPHANUMERIC, "Response time"),
        SLEFieldDefinition("NTran", 99, 7, FieldType.NUMERIC, "Trade number"),
        SLEFieldDefinition("YOMOrgTran", 106, 1, FieldType.ALPHANUMERIC, "Order type at trade origin"),
        SLEFieldDefinition("NTranKL", 107, 8, FieldType.NUMERIC, "TRS Trade Number"),
        SLEFieldDefinition("Filler", 115, 1, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("AdonCompOmApl", 116, 84, FieldType.ALPHANUMERIC, "Clearing data", True, CLEARING_DATA_AGGREGATE),
        SLEFieldDefinition("ZProdCpsTran", 200, 2, FieldType.NUMERIC, "Number of underlyings"),
        # REPETITIVE: Up to 40 underlyings (35 bytes each)
        SLEFieldDefinition("AdonProdCpsTran", 202, 35, FieldType.ALPHANUMERIC, 
                          "Underlying instruments", True, UNDERLYING_INSTRUMENT_AGGREGATE, max_occurrences=40),
    ]

class SLE0105:
    """SLE-0105 Execution Notice (227-1627 bytes) - WITH REPETITIVE UNDERLYINGS"""
    MIN_SIZE = 227
    MAX_SIZE = 1627
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0105)"),
        SLEFieldDefinition("DSaiOM", 20, 8, FieldType.NUMERIC, "Order entry date"),
        SLEFieldDefinition("NSeqOM", 28, 6, FieldType.NUMERIC, "Host Order Number"),
        SLEFieldDefinition("CValISIN", 34, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("CIdGrc", 46, 2, FieldType.ALPHANUMERIC, "Group ID"),
        SLEFieldDefinition("ISensOM", 48, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("QTitTran", 49, 12, FieldType.NUMERIC, "Traded quantity"),
        SLEFieldDefinition("PTran", 61, 10, FieldType.ALPHANUMERIC, "Trade price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("IPrsQTitRest", 71, 1, FieldType.ALPHANUMERIC, "Remaining quantity flag"),
        SLEFieldDefinition("QTitRestOm", 72, 12, FieldType.NUMERIC, "Remaining quantity"),
        SLEFieldDefinition("CIdAdfCie", 84, 8, FieldType.ALPHANUMERIC, "Counterpart Broker ID"),
        SLEFieldDefinition("YCpteOMCie", 92, 1, FieldType.ALPHANUMERIC, "Counterpart order origin"),
        SLEFieldDefinition("YOM", 93, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("NMsgRepoN", 94, 6, FieldType.NUMERIC, "Response Sequence Number"),
        SLEFieldDefinition("DMsgRepoN", 100, 8, FieldType.ALPHANUMERIC, "Response date"),
        SLEFieldDefinition("HMsgRepoN", 108, 6, FieldType.ALPHANUMERIC, "Response time"),
        SLEFieldDefinition("NTran", 114, 7, FieldType.NUMERIC, "Trade number"),
        SLEFieldDefinition("DTran", 121, 8, FieldType.ALPHANUMERIC, "Trade date"),
        SLEFieldDefinition("YPLimSaiOM", 129, 1, FieldType.ALPHANUMERIC, "Order type"),
        SLEFieldDefinition("YValiOmNSC", 130, 1, FieldType.ALPHANUMERIC, "Validity type"),
        SLEFieldDefinition("CGdsVal", 131, 1, FieldType.ALPHANUMERIC, "Instrument category"),
        SLEFieldDefinition("NTranKL", 132, 8, FieldType.NUMERIC, "TRS Trade Number"),
        SLEFieldDefinition("Filler", 140, 1, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("AdonCompOmApl", 141, 84, FieldType.ALPHANUMERIC, "Clearing data", True, CLEARING_DATA_AGGREGATE),
        SLEFieldDefinition("ZProdCpsTran", 225, 2, FieldType.NUMERIC, "Number of underlyings"),
        # REPETITIVE: Up to 40 underlyings
        SLEFieldDefinition("AdonProdCpsTran", 227, 35, FieldType.ALPHANUMERIC,
                          "Underlying instruments", True, UNDERLYING_INSTRUMENT_AGGREGATE, max_occurrences=40),
    ]

class SLE0106:
    """SLE-0106 Instrument State Change (69 bytes)"""
    SIZE = 69
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0106)"),
        SLEFieldDefinition("DSeaBs", 20, 8, FieldType.ALPHANUMERIC, "Trading date"),
        SLEFieldDefinition("HSeaBs", 28, 6, FieldType.ALPHANUMERIC, "Trading time"),
        SLEFieldDefinition("CValISIN", 34, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("CEtaVal", 46, 2, FieldType.ALPHANUMERIC, "Instrument state"),
        SLEFieldDefinition("CActModEtaVal", 48, 1, FieldType.ALPHANUMERIC, "Action code"),
        SLEFieldDefinition("HOvPgmVal", 49, 6, FieldType.ALPHANUMERIC, "Programmed opening time"),
        SLEFieldDefinition("DHEmisMsgSpi", 55, 14, FieldType.ALPHANUMERIC, "Transmission datetime"),
    ]

class SLE0138:
    """SLE-0138 Order Elimination (189 bytes)"""
    SIZE = 189
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0138)"),
        SLEFieldDefinition("DSaiOM", 20, 8, FieldType.NUMERIC, "Order entry date"),
        SLEFieldDefinition("NSeqOM", 28, 6, FieldType.NUMERIC, "Host Order Number"),
        SLEFieldDefinition("YMajOmNSC", 34, 1, FieldType.ALPHANUMERIC, "Order status"),
        SLEFieldDefinition("CValISIN", 35, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("QTitRestOm", 47, 12, FieldType.NUMERIC, "Remaining quantity"),
        SLEFieldDefinition("PLimSaiOM", 59, 10, FieldType.ALPHANUMERIC, "Price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("CIdAdfEmet", 69, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("YValiOmNSC", 77, 1, FieldType.ALPHANUMERIC, "Validity type"),
        SLEFieldDefinition("Filler1", 78, 1, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("DValiOM", 79, 8, FieldType.NUMERIC, "Validity date"),
        SLEFieldDefinition("ISensOM", 87, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("YPLimSaiOM", 88, 1, FieldType.ALPHANUMERIC, "Order type"),
        SLEFieldDefinition("NMsgRepoN", 89, 6, FieldType.NUMERIC, "Response sequence number"),
        SLEFieldDefinition("HMsgRepoN", 95, 6, FieldType.ALPHANUMERIC, "Response time"),
        SLEFieldDefinition("Filler2", 101, 4, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("AdonCompOmApl", 105, 84, FieldType.ALPHANUMERIC, "Clearing data", True, CLEARING_DATA_AGGREGATE),
    ]

class SLE0144_0182:
    """SLE-0144/0182 Error Message (101 bytes)"""
    SIZE = 101
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0144/0182)"),
        SLEFieldDefinition("CFonOrg", 20, 4, FieldType.NUMERIC, "Original function code"),
        SLEFieldDefinition("CEr", 24, 6, FieldType.NUMERIC, "Error code"),
        SLEFieldDefinition("LEr", 30, 71, FieldType.ALPHANUMERIC, "Error text"),
    ]

class SLE0147:
    """SLE-0147 Error Message for PAM Supervisor (319-403 bytes)"""
    MIN_SIZE = 319
    MAX_SIZE = 403
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0147)"),
        SLEFieldDefinition("CFonOrg", 20, 4, FieldType.NUMERIC, "Original function code"),
        SLEFieldDefinition("CEr", 24, 6, FieldType.NUMERIC, "Error code"),
        SLEFieldDefinition("LEr", 30, 71, FieldType.ALPHANUMERIC, "Error text"),
        SLEFieldDefinition("DSaiOM", 101, 8, FieldType.NUMERIC, "Order entry date"),
        SLEFieldDefinition("NSeqOM", 109, 6, FieldType.NUMERIC, "Host Order Number"),
        SLEFieldDefinition("CValISIN", 115, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("QTitTotOM", 127, 12, FieldType.NUMERIC, "Order total quantity"),
        SLEFieldDefinition("ISensOM", 139, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("PLimSaiOM", 140, 10, FieldType.ALPHANUMERIC, "Price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("CIdAdfEmet", 150, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("NMsgRepoN", 158, 6, FieldType.NUMERIC, "Response Sequence Number"),
        SLEFieldDefinition("HMsgRepoN", 164, 6, FieldType.ALPHANUMERIC, "Response time"),
        SLEFieldDefinition("YPLimSaiOM", 170, 1, FieldType.ALPHANUMERIC, "Order type"),
        SLEFieldDefinition("YValiOmNSC", 171, 1, FieldType.ALPHANUMERIC, "Validity type"),
        SLEFieldDefinition("DValiOM", 172, 8, FieldType.NUMERIC, "Validity date"),
        SLEFieldDefinition("QTitMinOM", 180, 12, FieldType.NUMERIC, "Minimum quantity"),
        SLEFieldDefinition("QTitDvlOM", 192, 12, FieldType.NUMERIC, "Disclosed quantity"),
        SLEFieldDefinition("YOM", 204, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("ICfmOM", 205, 1, FieldType.NUMERIC, "Confirmation flag"),
        SLEFieldDefinition("PDchOmStop", 206, 10, FieldType.ALPHANUMERIC, "Stop trigger price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("Filler1", 216, 6, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("QRestModAtd", 222, 12, FieldType.NUMERIC, "Expected remaining quantity"),
        SLEFieldDefinition("Filler2", 234, 1, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("AdonCompOmAplKL", 235, 84, FieldType.ALPHANUMERIC, "Clearing data", True, CLEARING_DATA_AGGREGATE),
    ]

class SLE0172:
    """SLE-0172 Confirmation of Order (289 bytes)"""
    SIZE = 289
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0172)"),
        SLEFieldDefinition("DSaiOM", 20, 8, FieldType.NUMERIC, "Order entry date"),
        SLEFieldDefinition("NSeqOM", 28, 6, FieldType.NUMERIC, "Host Order Number"),
        SLEFieldDefinition("YMajOmNSC", 34, 1, FieldType.ALPHANUMERIC, "Order status"),
        SLEFieldDefinition("CValISIN", 35, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("QTitTotOM", 47, 12, FieldType.NUMERIC, "Order total quantity"),
        SLEFieldDefinition("ISensOM", 59, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("PLimSaiOM", 60, 10, FieldType.ALPHANUMERIC, "Price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("CIdAdfEmet", 70, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("NMsgRepoN", 78, 6, FieldType.NUMERIC, "Response Sequence Number"),
        SLEFieldDefinition("HMsgRepoN", 84, 6, FieldType.ALPHANUMERIC, "Response time"),
        SLEFieldDefinition("YPLimSaiOM", 90, 1, FieldType.ALPHANUMERIC, "Order type"),
        SLEFieldDefinition("QTitXteIntrOM", 91, 12, FieldType.NUMERIC, "Matched quantity at entry"),
        SLEFieldDefinition("CFonOrg", 103, 4, FieldType.NUMERIC, "Original function code"),
        SLEFieldDefinition("DSaiOmIni", 107, 8, FieldType.ALPHANUMERIC, "Original order date"),
        SLEFieldDefinition("NSeqOMIni", 115, 6, FieldType.NUMERIC, "Original Host Order Number"),
        SLEFieldDefinition("YValiOmNSC", 121, 1, FieldType.ALPHANUMERIC, "Validity type"),
        SLEFieldDefinition("DValiOM", 122, 8, FieldType.NUMERIC, "Validity date"),
        SLEFieldDefinition("QTitMinOM", 130, 12, FieldType.NUMERIC, "Minimum quantity"),
        SLEFieldDefinition("QTitDvlOM", 142, 12, FieldType.NUMERIC, "Disclosed quantity"),
        SLEFieldDefinition("YOM", 154, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("ICfmOM", 155, 1, FieldType.NUMERIC, "Confirmation flag"),
        SLEFieldDefinition("QTitRestOmIni", 156, 12, FieldType.NUMERIC, "Original remaining quantity"),
        SLEFieldDefinition("PDchOmStop", 168, 10, FieldType.ALPHANUMERIC, "Stop trigger price", True, PRICE_AGGREGATE),
        SLEFieldDefinition("Filler1", 178, 6, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("Filler2", 184, 1, FieldType.ALPHANUMERIC, "Filler"),
        SLEFieldDefinition("AdonCompOmAplKL", 185, 84, FieldType.ALPHANUMERIC, "Clearing data", True, CLEARING_DATA_AGGREGATE),
        SLEFieldDefinition("DHPriOM", 269, 20, FieldType.ALPHANUMERIC, "Order priority datetime"),
    ]

class SLE0175:
    """SLE-0175 Confirmation of Global Order Cancellation (70 bytes)"""
    SIZE = 70
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0175)"),
        SLEFieldDefinition("DSeaBs", 20, 8, FieldType.ALPHANUMERIC, "Trading date"),
        SLEFieldDefinition("HSeaBs", 28, 6, FieldType.ALPHANUMERIC, "Trading time"),
        SLEFieldDefinition("CIdAdfEmet", 34, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("CIdGrc", 42, 2, FieldType.ALPHANUMERIC, "Group ID"),
        SLEFieldDefinition("CValISIN", 44, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("ISensOM", 56, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("YCpteOM", 57, 1, FieldType.ALPHANUMERIC, "Order origin"),
        SLEFieldDefinition("YOM", 58, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("CIdItf", 59, 11, FieldType.ALPHANUMERIC, "Trader interface ID"),
    ]

class SLE0181:
    """SLE-0181 Confirmation of Global Order Cancellation from Broker (92 bytes)"""
    SIZE = 92
    
    FIELDS = [
        SLEFieldDefinition("LRfIntAdfMsg", 0, 16, FieldType.ALPHANUMERIC, "Internal reference"),
        SLEFieldDefinition("CFon", 16, 4, FieldType.NUMERIC, "Function code (0181)"),
        SLEFieldDefinition("DSeaBs", 20, 8, FieldType.ALPHANUMERIC, "Trading date"),
        SLEFieldDefinition("HSeaBs", 28, 6, FieldType.ALPHANUMERIC, "Trading time"),
        SLEFieldDefinition("CIdAdfEmet", 34, 8, FieldType.ALPHANUMERIC, "Broker ID"),
        SLEFieldDefinition("CIdGrc", 42, 2, FieldType.ALPHANUMERIC, "Group ID"),
        SLEFieldDefinition("CValISIN", 44, 12, FieldType.ALPHANUMERIC, "Instrument ID"),
        SLEFieldDefinition("ISensOM", 56, 1, FieldType.ALPHANUMERIC, "Order side"),
        SLEFieldDefinition("YCpteOM", 57, 1, FieldType.ALPHANUMERIC, "Order origin"),
        SLEFieldDefinition("YOM", 58, 1, FieldType.ALPHANUMERIC, "Order technical origin"),
        SLEFieldDefinition("CIdItf", 59, 11, FieldType.ALPHANUMERIC, "Trader interface ID"),
        SLEFieldDefinition("CIdNgSai", 70, 8, FieldType.ALPHANUMERIC, "Trader ID"),
        SLEFieldDefinition("DHEmisMsgSpi", 78, 14, FieldType.ALPHANUMERIC, "Transmission datetime"),
    ]

# ============================================================================
# MESSAGE TYPE REGISTRY
# ============================================================================

MESSAGE_REGISTRY = {
    "0001": SLE0001_0002,
    "0002": SLE0001_0002,
    "0003": SLE0003,
    "0065": SLE0065,
    "0100": SLE0100,
    "0101": SLE0101_0102,
    "0102": SLE0101_0102,
    "0103": SLE0103,
    "0105": SLE0105,
    "0106": SLE0106,
    "0138": SLE0138,
    "0144": SLE0144_0182,
    "0182": SLE0144_0182,
    "0147": SLE0147,
    "0172": SLE0172,
    "0175": SLE0175,
    "0181": SLE0181,
}

# ============================================================================
# PUBLIC API FUNCTIONS
# ============================================================================

def get_message_structure(message_type: str, raw_length: Optional[int] = None) -> Optional[List[SLEFieldDefinition]]:
    """Get field structure for a message type.

    For 0001/0002, pass the actual raw message length (raw_length) so a
    cross order's extra 11 sell side fields are included in the structure
    only when they're actually present , a plain A/V order's edit form
    should not show 11 blank "_cross" fields it will never use.
    """
    msg_class = MESSAGE_REGISTRY.get(message_type)
    if not msg_class:
        return None
    if raw_length is not None and is_cross_order_length(message_type, raw_length):
        return SLE0001_0002_FIELDS_WITH_CROSS
    return msg_class.FIELDS

def parse_message(message_type: str, raw_message: str) -> Optional[Dict[str, str]]:
    """Parse a raw SLE message into fields"""
    msg_class = MESSAGE_REGISTRY.get(message_type)
    if not msg_class:
        return None
    fields = msg_class.FIELDS
    if is_cross_order_length(message_type, len(raw_message)):
        fields = SLE0001_0002_FIELDS_WITH_CROSS
    return SLEMessageParser.parse(raw_message, fields)

def build_message(message_type: str, fields_data: Dict[str, str]) -> Optional[str]:
    """Build a raw SLE message from fields"""
    msg_class = MESSAGE_REGISTRY.get(message_type)
    if msg_class:
        size = getattr(msg_class, 'MAX_SIZE', getattr(msg_class, 'SIZE', 0))
        # 0001/0002 always build against MAX_SIZE (311) already — this was
        # the existing behavior for every 0001/0002 build, cross or not, so
        # always including the "_cross" field definitions here is a no-op
        # for a normal order (those keys are simply absent from fields_data,
        # and build() already pads any missing field with spaces).
        fields = SLE0001_0002_FIELDS_WITH_CROSS if message_type in ("0001", "0002") else msg_class.FIELDS
        return SLEMessageParser.build(fields_data, fields, size)
    return None

def get_message_size_info(message_type: str) -> Optional[Dict[str, int]]:
    """Get size information for a message type"""
    msg_class = MESSAGE_REGISTRY.get(message_type)
    if msg_class:
        result = {}
        if hasattr(msg_class, 'MIN_SIZE'):
            result['min_size'] = msg_class.MIN_SIZE
        if hasattr(msg_class, 'MAX_SIZE'):
            result['max_size'] = msg_class.MAX_SIZE
        if hasattr(msg_class, 'SIZE'):
            result['size'] = msg_class.SIZE
        return result
    return None

def detect_message_type(raw_message: str) -> Optional[str]:
    """Detect message type from CFon field (offset 16, length 4)"""
    if len(raw_message) >= 20:
        cfon = raw_message[16:20].strip()
        if cfon in MESSAGE_REGISTRY:
            return cfon
    return None
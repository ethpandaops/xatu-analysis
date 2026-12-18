"""
Validator metadata utilities for Ethereum beacon chain analysis

Functions for loading validator consensus client and entity information.
"""
import pandas as pd
from sqlalchemy import text
from ..database import get_database_connection, get_routed_connection
import streamlit as st


@st.cache_data(ttl=3600)  # Cache for 1 hour
def load_blockprint_clients(network, cluster_name=None):
    """Load blockprint client information for validators.
    
    Args:
        network (str): Network name (mainnet, holesky, sepolia)
        cluster_name (str, optional): ClickHouse cluster name. If None, uses default cluster.
        
    Returns:
        dict: Mapping of proposer_index -> blockprint_client. Returns empty dict if no data available.
    """
    connection = get_database_connection(cluster_name)
    if connection is None:
        return {}
        
    try:
        # Electra epochs by network:
        # - mainnet: epoch 364032 = slot 11,649,024
        # - holesky: epoch 105088 = slot 3,362,816
        # - sepolia: epoch 378368 = slot 12,107,776
        electra_slots = {
            'mainnet': 364032 * 32,  # 11,649,024
            'holesky': 105088 * 32,  # 3,362,816
            'sepolia': 378368 * 32   # 12,107,776
        }
        electra_slot = electra_slots.get(network, 364032 * 32)  # Default to mainnet if unknown
        
        blockprint_query = text("""
        WITH pre_electra_blockprint AS (
            SELECT DISTINCT
                proposer_index,
                argMax(best_guess_single, slot) as blockprint_client
            FROM
                default.beacon_block_classification
            WHERE
                slot < :electra_slot
            GROUP BY
                proposer_index
        ),
        all_validators AS (
            SELECT DISTINCT proposer_index
            FROM canonical_beacon_block
            WHERE meta_network_name = :network
        )
        
        SELECT
            av.proposer_index,
            COALESCE(peb.blockprint_client, 'unknown') AS blockprint_client
        FROM
            all_validators av
        LEFT JOIN
            pre_electra_blockprint peb ON peb.proposer_index = av.proposer_index
        """)
        
        result = connection.execute(blockprint_query, {"network": network, "electra_slot": electra_slot}).fetchall()
        
        # Convert to DataFrame
        blockprint_df = pd.DataFrame(result, columns=['proposer_index', 'blockprint_client'])
        
        # Create a dictionary with validator index as key and blockprint client as value
        blockprint_map = {}
        for _, row in blockprint_df.iterrows():
            client = row['blockprint_client']
            if client is None or pd.isna(client) or client == '':
                client = 'unknown'
            blockprint_map[row['proposer_index']] = client
        
        return blockprint_map
    except Exception as e:
        # Log the error but don't fail - return empty dict for graceful fallback
        # This handles cases where the blockprint tables might not have data
        import logging
        logging.warning(f"Could not load blockprint clients for network {network}: {str(e)}")
        return {}
    finally:
        connection.close()


@st.cache_data(ttl=3600)  # Cache for 1 hour
def load_validator_entities(network, cluster_name=None):
    """Load each validator's current organisation from the CBT dim_validator_attribution table.

    Args:
        network (str): Network name (mainnet, hoodi, sepolia)
        cluster_name (str, optional): Unused; the query always runs on the CBT cluster.

    Returns:
        dict: Mapping of validator index -> organisation, such as lido, coinbase or whale_<withdrawal address>.
            Unattributed validators are left out, so callers fall back to 'unknown'. Returns an empty dict
            when the network has no attribution.
    """
    entity_query = f"""
        SELECT validator_index, organisation
        FROM `{network}`.dim_validator_attribution FINAL
        -- The CBT cluster refuses queries that don't filter on the primary key (force_primary_key).
        WHERE validator_index >= 0
            AND to_epoch IS NULL
            AND organisation != ''
    """

    connection = get_routed_connection(entity_query, cluster_name)
    if connection is None:
        return {}

    try:
        result = connection.execute(text(entity_query)).fetchall()
        return {validator_index: organisation for validator_index, organisation in result}
    except Exception as e:
        # Log the error but don't fail - return empty dict for graceful fallback
        # This handles networks without a CBT database or without attribution
        import logging
        logging.warning(f"Could not load validator entities for network {network}: {str(e)}")
        return {}
    finally:
        connection.close()

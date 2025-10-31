# -*- coding: utf-8 -*-
{
    'name': "Bill and Hold Management",
    'version': '1.0',
    'summary': """
        Implements a bill-and-hold process by moving stock to a virtual
        location upon invoicing, before final delivery.""",
    'description': """
        This module enhances the sales workflow for bill-and-hold scenarios by:
        - Creating a dedicated 'Billed' virtual location.
        - Automatically moving stock to this location when an invoice is validated.
        - Assigning the customer as the owner of the stock in the virtual location.
        - Allowing the final delivery to be processed from this new location.
    """,
    'author': "DPS-2025",
    'category': 'Sales/Inventory',
    'depends': [
        'sale_management',
        'stock',
        'account',
    ],
    'data': [
        'security/ir.model.access.csv',
        'data/stock_location_data.xml', 
        'views/stock_picking_view.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
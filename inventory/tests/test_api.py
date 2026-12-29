"""
Tests for Inventory API endpoints.
"""
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from django.contrib.auth import get_user_model
from registration.models import OKUser, Profile, MediaAuthority
from inventory.models import (
    InventoryItem, InventoryUnit, Category, Location, Organization, Manufacturer
)


class InventoryAPIPermissionTest(APITestCase):
    """Test cases for Inventory API permissions."""
    
    def setUp(self):
        """Set up test data."""
        # Create media authority
        self.media_authority = MediaAuthority.objects.create(name='Test Authority')
        
        # Create test users
        self.member_user = OKUser.objects.create_user(
            email='member@example.com',
            password='testpass123'
        )
        self.member_profile = Profile.objects.create(
            okuser=self.member_user,
            first_name='Member',
            last_name='User',
            member=True,
            media_authority=self.media_authority
        )
        
        self.non_member_user = OKUser.objects.create_user(
            email='nonmember@example.com',
            password='testpass123'
        )
        self.non_member_profile = Profile.objects.create(
            okuser=self.non_member_user,
            first_name='Non-Member',
            last_name='User',
            member=False,
            media_authority=self.media_authority
        )
        
        # Create organizations
        self.state_org = Organization.objects.create(
            name='MSA',  # State media authority
            description='State Media Authority'
        )
        self.org_owner = Organization.objects.create(
            name='OKMQ',  # Organization owner
            description='Organization Owner'
        )
        self.other_org = Organization.objects.create(
            name='Other Org',
            description='Other Organization'
        )
        
        # Create manufacturer
        self.manufacturer = Manufacturer.objects.create(
            name='Test Manufacturer'
        )
        
        # Create location
        self.location = Location.objects.create(
            name='Test Location'
        )
        
        # Create category
        self.category = Category.objects.create(
            name='Test Category'
        )
        
        # Create inventory items with different owners
        self.state_item = InventoryItem.objects.create(
            inventory_number='OK-001',
            description='State Item',
            quantity=5,
            status='in_stock',
            available_for_rent=True,
            owner=self.state_org,
            manufacturer=self.manufacturer,
            category=self.category,
            location=self.location
        )
        
        self.org_item = InventoryItem.objects.create(
            inventory_number='OK-002',
            description='Org Item',
            quantity=3,
            status='in_stock',
            available_for_rent=True,
            owner=self.org_owner,
            manufacturer=self.manufacturer,
            category=self.category,
            location=self.location
        )
        
        self.other_item = InventoryItem.objects.create(
            inventory_number='OK-003',
            description='Other Item',
            quantity=2,
            status='in_stock',
            available_for_rent=True,
            owner=self.other_org,
            manufacturer=self.manufacturer,
            category=self.category,
            location=self.location
        )

        # The API requires authentication (DRF default IsAuthenticated), so
        # authenticate as a member by default; individual tests override this.
        self.client.force_authenticate(user=self.member_user)

    def test_member_user_inventory_access(self):
        """Test that member users can access state and organization items."""
        self.client.force_authenticate(user=self.member_user)
        
        # Include user_id in the request to simulate proper API usage
        url = reverse('inventory:inventoryitem-list') + f'?user_id={self.member_user.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Handle both paginated and non-paginated responses
        if isinstance(response.data, dict) and 'results' in response.data:
            # Paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data['results']]
        else:
            # Non-paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data]
        self.assertIn('OK-001', inventory_numbers)  # State item
        self.assertIn('OK-002', inventory_numbers)  # Organization item
        self.assertNotIn('OK-003', inventory_numbers)  # Other item
    
    def test_non_member_user_inventory_access(self):
        """Test that non-member users can only access state items."""
        self.client.force_authenticate(user=self.non_member_user)
        
        # Include user_id in the request to simulate proper API usage
        url = reverse('inventory:inventoryitem-list') + f'?user_id={self.non_member_user.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Handle both paginated and non-paginated responses
        if isinstance(response.data, dict) and 'results' in response.data:
            # Paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data['results']]
        else:
            # Non-paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data]
        self.assertIn('OK-001', inventory_numbers)  # State item
        self.assertNotIn('OK-002', inventory_numbers)  # Organization item
        self.assertNotIn('OK-003', inventory_numbers)  # Other item
    
    def test_members_get_no_internal_data(self):
        """Serial numbers, purchase data and notes are for the staff."""
        InventoryUnit.objects.create(
            item=self.state_item, serial_number='SN-1', purchase_cost=99, notes='internal')
        url = reverse('inventory:inventoryitem-detail', kwargs={'pk': self.state_item.pk})
        data = self.client.get(url).data
        self.assertEqual(set(data), {
            'id', 'inventory_number', 'description', 'manufacturer', 'category', 'location',
            'quantity', 'status', 'owner', 'available_for_rent', 'reserved_quantity', 'rented_quantity'})

        self.client.force_authenticate(user=OKUser.objects.create_user(
            email='staff@example.com', password='x', is_staff=True))
        data = self.client.get(url).data
        self.assertEqual(data['units'][0]['notes'], 'internal')
        self.assertIn('SN-1', data['serial_number'])

    def test_members_see_only_what_they_can_rent(self):
        """The id of somebody else opens nothing, items not for rent are hidden."""
        staff = OKUser.objects.create_user(email='staff@example.com', password='x', is_staff=True)
        InventoryItem.objects.create(
            inventory_number='OK-009', description='Server', quantity=1, status='in_stock',
            available_for_rent=False, owner=self.state_org, location=self.location)
        self.client.force_authenticate(user=self.non_member_user)
        for query in ('', f'?user_id={staff.id}', f'?user_id={self.member_user.id}'):
            response = self.client.get(reverse('inventory:inventoryitem-list') + query)
            self.assertEqual(
                [item['inventory_number'] for item in response.data['results']], ['OK-001'])

    def test_anonymous_user_inventory_access(self):
        """Test that anonymous users are denied (API requires authentication)."""
        self.client.force_authenticate(user=None)
        url = reverse('inventory:inventoryitem-list')
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_inventory_item_filters(self):
        """Test filtering options for inventory items."""
        # Test available_for_rent filter
        url = reverse('inventory:inventoryitem-list') + f'?user_id={self.member_user.id}&available_for_rent=true'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Handle both paginated and non-paginated responses
        if isinstance(response.data, dict) and 'results' in response.data:
            # Paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data['results']]
        else:
            # Non-paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data]
            
        # All our test items are available for rent, so should be included
        self.assertIn('OK-001', inventory_numbers)
        self.assertIn('OK-002', inventory_numbers)
    
    def test_inventory_item_status_filter(self):
        """Test status filter for inventory items."""
        # Create an item with different status
        rented_item = InventoryItem.objects.create(
            inventory_number='OK-004',
            description='Rented Item',
            quantity=1,
            status='rented',  # Different status
            available_for_rent=True,
            owner=self.state_org,
            manufacturer=self.manufacturer,
            category=self.category,
            location=self.location
        )
        
        # Filter for 'in_stock' items (default behavior)
        url = reverse('inventory:inventoryitem-list') + f'?user_id={self.member_user.id}&status=in_stock'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Handle both paginated and non-paginated responses
        if isinstance(response.data, dict) and 'results' in response.data:
            # Paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data['results']]
        else:
            # Non-paginated response
            inventory_numbers = [item['inventory_number'] for item in response.data]
            
        # Should only see in_stock items
        self.assertIn('OK-001', inventory_numbers)
        self.assertIn('OK-002', inventory_numbers)
        self.assertNotIn('OK-004', inventory_numbers)
    
    def test_check_availability_action(self):
        """Test the check_availability action."""
        url = reverse('inventory:inventoryitem-check-availability', kwargs={'pk': self.state_item.pk})
        
        # Test with sufficient quantity
        response = self.client.get(url, {'quantity': 2})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['available'])
        self.assertEqual(response.data['available_quantity'], 5)  # Original quantity 5, none reserved/rented
        
        # Test with insufficient quantity
        response = self.client.get(url, {'quantity': 10})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['available'])
        self.assertEqual(response.data['available_quantity'], 5)
    
    def test_check_availability_invalid_item(self):
        """Test check_availability with invalid item ID."""
        url = reverse('inventory:inventoryitem-check-availability', kwargs={'pk': 999})
        response = self.client.get(url, {'quantity': 1})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        # For 404 responses, the data structure might be different
        if 'available' in response.data:
            self.assertFalse(response.data['available'])
    
    def test_check_availability_invalid_quantity(self):
        """Test check_availability with invalid quantity parameter."""
        url = reverse('inventory:inventoryitem-check-availability', kwargs={'pk': self.state_item.pk})
        response = self.client.get(url, {'quantity': 'invalid'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['available'])
    
    def test_available_quantity_action(self):
        """Test the available_quantity action."""
        url = reverse('inventory:inventoryitem-available-quantity', kwargs={'pk': self.state_item.pk})
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['available_quantity'], 5)  # Original quantity 5, none reserved/rented
    
    def test_available_quantity_invalid_item(self):
        """Test available_quantity with invalid item ID."""
        url = reverse('inventory:inventoryitem-available-quantity', kwargs={'pk': 99999})
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        # For 404 responses, the data structure might be different
        if 'available_quantity' in response.data:
            self.assertEqual(response.data['available_quantity'], 0)


class CategoryAPITest(APITestCase):
    """Test cases for Category API endpoints."""
    
    def setUp(self):
        """Set up test data."""
        self.user = OKUser.objects.create_user(
            email='categoryapi@example.com', password='testpass123')
        self.client.force_authenticate(user=self.user)
        self.category1 = Category.objects.create(
            name='Electronics',
            description='Electronic devices'
        )
        self.category2 = Category.objects.create(
            name='Furniture',
            description='Furniture items'
        )
    
    def test_list_categories(self):
        """Test listing all categories."""
        url = reverse('inventory:category-list')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Handle both paginated and non-paginated responses
        if isinstance(response.data, dict) and 'results' in response.data:
            # Paginated response
            self.assertEqual(len(response.data['results']), 2)
            category_names = [cat['name'] for cat in response.data['results']]
        else:
            # Non-paginated response
            self.assertEqual(len(response.data), 2)
            category_names = [cat['name'] for cat in response.data]
        
        # Check that both categories are in the response
        self.assertIn('Electronics', category_names)
        self.assertIn('Furniture', category_names)


class LocationAPITest(APITestCase):
    """Test cases for Location API endpoints."""
    
    def setUp(self):
        """Set up test data."""
        self.user = OKUser.objects.create_user(
            email='locationapi@example.com', password='testpass123')
        self.client.force_authenticate(user=self.user)
        self.location1 = Location.objects.create(name='Room A')
        self.location2 = Location.objects.create(name='Room B')
    
    def test_list_locations(self):
        """Test listing all locations."""
        url = reverse('inventory:location-list')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Handle both paginated and non-paginated responses
        if isinstance(response.data, dict) and 'results' in response.data:
            # Paginated response
            self.assertEqual(len(response.data['results']), 2)
            location_names = [loc['name'] for loc in response.data['results']]
        else:
            # Non-paginated response
            self.assertEqual(len(response.data), 2)
            location_names = [loc['name'] for loc in response.data]
        
        # Check that both locations are in the response
        self.assertIn('Room A', location_names)
        self.assertIn('Room B', location_names)


class OrganizationAPITest(APITestCase):
    """Test cases for Organization API endpoints."""
    
    def setUp(self):
        """Set up test data."""
        self.user = OKUser.objects.create_user(
            email='organizationapi@example.com', password='testpass123')
        self.client.force_authenticate(user=self.user)
        self.org1 = Organization.objects.create(
            name='Organization A',
            description='First organization'
        )
        self.org2 = Organization.objects.create(
            name='Organization B',
            description='Second organization'
        )
    
    def test_list_organizations(self):
        """Test listing all organizations."""
        url = reverse('inventory:organization-list')
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Handle both paginated and non-paginated responses. Don't assert an
        # exact total: migrations seed default organizations, so only check
        # that the two created here are listed.
        if isinstance(response.data, dict) and 'results' in response.data:
            org_names = [org['name'] for org in response.data['results']]
        else:
            org_names = [org['name'] for org in response.data]

        # Check that both organizations are in the response
        self.assertIn('Organization A', org_names)
        self.assertIn('Organization B', org_names)